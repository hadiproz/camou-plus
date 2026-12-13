"""One browser page per session, with shared sync and async capture semantics."""

from collections import deque
from contextlib import AsyncExitStack, ExitStack
from typing import Any, Self
from weakref import WeakKeyDictionary

from camoucore.camoucat import AsyncCamoucat, Camoucat

from .._document import build_document
from ..utils.endpoint_extractor import classify_endpoint
from ..utils.options import normalize_formats
from ..utils.sanitize import SNAPSHOT_SCRIPT, normalize_mode
from .annotate import async_capture_annotated_screenshot, capture_annotated_screenshot, save_png
from .healing import (HealingStore, async_click_with_healing, async_fill_with_healing,
                      click_with_healing, fill_with_healing)
from .snapshot import SnapshotResult, async_take_snapshot, resolve_ref, take_snapshot


def _read_options(opts):
    opts["format_map"] = normalize_formats(opts.get("formats", ["markdown", "html", "links"]))
    opts["mode"] = normalize_mode(opts.get("sanitize_for_ai"))
    return opts


class _Session:
    def __init__(self, headless=True, storage_state=None, healing_db=None, main_world_eval=False,
                 **launch_options):
        self._launch = dict(headless=headless, main_world_eval=main_world_eval, **launch_options)
        self._storage = storage_state
        self._db = healing_db
        self._network = deque(maxlen=1000)
        self._pending = WeakKeyDictionary()
        self._latest: SnapshotResult | None = None
        self._response = None
        self.page = None

    def _attach(self, page, stack):
        self.store = stack.enter_context(HealingStore(self._db)) if self._db is not False else None
        self._network.clear()
        self._pending.clear()
        self._latest = self._response = None
        page.on("request", self._on_request)
        page.on("response", self._on_response)
        page.on("framenavigated", self._navigated)
        self.page = page

    def _on_request(self, request):
        entry = {"url": request.url, "method": request.method, "status": None,
                 "resource_type": request.resource_type, "classification": classify_endpoint(request.url)}
        self._network.append(entry)
        self._pending[request] = entry

    def _on_response(self, response):
        request = response.request
        if entry := self._pending.pop(request, None):
            entry["status"] = response.status
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            self._response = response

    def _navigated(self, frame):
        if frame == self.page.main_frame:
            self._latest = None
            if self._response and frame.url.split("#")[0] != self._response.url.split("#")[0]:
                self._response = None

    def _log(self, limit):
        return [item.copy() for item in list(self._network)[-limit:]] if limit > 0 else []

    def _target(self, target):
        target = self._resolve(target)
        return self.page.locator(target) if isinstance(target, str) else target

    def _resolve(self, target):
        if not isinstance(target, str) or not target.startswith("@e"):
            return target
        if self._latest is None:
            raise ValueError("Call snapshot() before using element references")
        return resolve_ref(self.page, self._latest, target)

    def _evaluate(self, script):
        if script.lstrip().startswith("mw:") and not self._launch["main_world_eval"]:
            raise ValueError("mw: requires main_world_eval=True")
        return self.page.evaluate(script)

    def _scroll(self, direction, amount):
        if direction not in {"up", "down", "left", "right"}:
            raise ValueError("Expected up, down, left or right")
        delta = -amount if direction in {"up", "left"} else amount
        vector = [0, delta] if direction in {"up", "down"} else [delta, 0]
        return self.page.evaluate("delta => window.scrollBy(...delta)", vector)

    def _wait(self, milliseconds, selector):
        if selector is not None:
            return self._target(selector).wait_for(timeout=milliseconds)
        return self.page.wait_for_timeout(1000 if milliseconds is None else milliseconds)

    def _document(self, snapshot, opts):
        response = self._response
        url = self.page.url
        return build_document(snapshot, response.request.url if response else url, url,
                              response.status if response else 0, response.headers if response else {}, opts)


class CamouSession(_Session):
    def start(self) -> Self:
        if self.page is None:
            with ExitStack() as stack:
                browser = stack.enter_context(Camoucat(**self._launch))
                page = browser.new_page(storage_state=self._storage)
                stack.callback(page.close)
                self._attach(page, stack)
                self._stack = stack.pop_all()
        return self

    __enter__ = start

    def close(self) -> None:
        if self.page is not None:
            try:
                self._stack.close()
            finally:
                self.page = None

    def __exit__(self, *exc: object) -> None:
        self.close()

    def goto(self, url, wait_until="domcontentloaded", timeout=30000):
        self.start()
        self.page.goto(url, wait_until=wait_until, timeout=timeout)
        return self.page.url

    def snapshot(self, scope="body", interactive_only=False) -> SnapshotResult:
        self._latest = take_snapshot(self.page, scope, interactive_only)
        return self._latest

    def click(self, target, heal=True, hint=None):
        return click_with_healing(self.page, self._resolve(target), self.store if heal else None,
                                  hint if heal else None)

    def fill(self, target, text, heal=True, hint=None):
        return fill_with_healing(self.page, self._resolve(target), text, self.store if heal else None,
                                 hint if heal else None)

    def press(self, target, key):
        self._target(target).press(key)

    def select(self, target, value):
        return self._target(target).select_option(value)

    def hover(self, target):
        self._target(target).hover()

    def scroll(self, direction="down", amount=600):
        return self._scroll(direction, amount)

    def wait(self, milliseconds=None, selector=None):
        return self._wait(milliseconds, selector)

    def eval(self, script):
        return self._evaluate(script)

    def read(self, **kwargs):
        opts = _read_options(kwargs)
        raw = self.page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
        return self._document(raw, opts)

    def shot(self, path=None, annotate=False, full_page=False):
        if annotate:
            return capture_annotated_screenshot(self.page, self._latest or self.snapshot(), path, full_page)
        return save_png(self.page.screenshot(full_page=full_page, caret="initial"), path)

    def save_state(self, path):
        self.page.context.storage_state(path=path)
        return str(path)

    def network_log(self, limit=100):
        return self._log(limit)


class AsyncCamouSession(_Session):
    async def start(self) -> Self:
        if self.page is None:
            async with AsyncExitStack() as stack:
                browser = await stack.enter_async_context(AsyncCamoucat(**self._launch))
                page = await browser.new_page(storage_state=self._storage)
                stack.push_async_callback(page.close)
                self._attach(page, stack)
                self._stack = stack.pop_all()
        return self

    __aenter__ = start

    async def close(self) -> None:
        if self.page is not None:
            try:
                await self._stack.aclose()
            finally:
                self.page = None

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def goto(self, url, wait_until="domcontentloaded", timeout=30000):
        await self.start()
        await self.page.goto(url, wait_until=wait_until, timeout=timeout)
        return self.page.url

    async def snapshot(self, scope="body", interactive_only=False) -> SnapshotResult:
        self._latest = await async_take_snapshot(self.page, scope, interactive_only)
        return self._latest

    async def click(self, target, heal=True, hint=None):
        return await async_click_with_healing(self.page, self._resolve(target), self.store if heal else None,
                                              hint if heal else None)

    async def fill(self, target, text, heal=True, hint=None):
        return await async_fill_with_healing(self.page, self._resolve(target), text, self.store if heal else None,
                                             hint if heal else None)

    async def press(self, target, key):
        await self._target(target).press(key)

    async def select(self, target, value):
        return await self._target(target).select_option(value)

    async def hover(self, target):
        await self._target(target).hover()

    async def scroll(self, direction="down", amount=600):
        return await self._scroll(direction, amount)

    async def wait(self, milliseconds=None, selector=None):
        return await self._wait(milliseconds, selector)

    async def eval(self, script):
        return await self._evaluate(script)

    async def read(self, **kwargs: Any):
        opts = _read_options(kwargs)
        raw = await self.page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
        return self._document(raw, opts)

    async def shot(self, path=None, annotate=False, full_page=False):
        if annotate:
            snapshot = self._latest or await self.snapshot()
            return await async_capture_annotated_screenshot(self.page, snapshot, path, full_page)
        return save_png(await self.page.screenshot(full_page=full_page, caret="initial"), path)

    async def save_state(self, path):
        await self.page.context.storage_state(path=path)
        return str(path)

    async def network_log(self, limit=100):
        return self._log(limit)
