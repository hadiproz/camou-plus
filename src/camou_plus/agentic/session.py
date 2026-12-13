"""One browser context per session, with page-local snapshots and responses."""

import base64
import time
from collections import deque
from contextlib import AsyncExitStack, ExitStack
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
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


@dataclass
class _Tab:
    snapshot: SnapshotResult | None = None
    response: Any = None


class _Session:
    def __init__(self, headless=True, storage_state=None, healing_db=None, main_world_eval=False,
                 **launch_options):
        self._launch = dict(headless=headless, main_world_eval=main_world_eval, **launch_options)
        self._storage = storage_state
        self._db = healing_db
        self._network = deque(maxlen=1000)
        self._console = deque(maxlen=1000)
        self._pending = WeakKeyDictionary()
        self._tabs = {}
        self.page = None

    def _attach(self, context, stack):
        self.store = stack.enter_context(HealingStore(self._db)) if self._db is not False else None
        self._tabs.clear()
        self._network.clear()
        self._console.clear()
        self._pending.clear()
        context.on("page", self._attach_page)
        context.on("request", self._on_request)
        context.on("response", self._on_response)

    def _attach_page(self, page):
        self._tabs[page] = _Tab()
        page.on("close", self._closed)
        page.on("framenavigated", self._navigated)
        page.on("console", lambda msg: self._console.append(
            {"type": msg.type, "text": msg.text, "url": page.url}))
        page.on("pageerror", lambda exc: self._console.append(
            {"type": "pageerror", "text": str(exc), "url": page.url}))

    def _closed(self, page):
        self._tabs.pop(page, None)
        if page == self.page and self._tabs:
            self.page = next(reversed(self._tabs))

    @property
    def _tab(self):
        return self._tabs[self.page]

    def _at(self, index):
        if not 0 <= index < len(self._tabs):
            raise IndexError(f"No tab at index {index}")
        return list(self._tabs)[index]

    def _tab_info(self, page):
        return {"index": list(self._tabs).index(page), "url": page.url, "active": page == self.page}

    def _on_request(self, request):
        entry = {"url": request.url, "method": request.method, "status": None,
                 "resource_type": request.resource_type, "classification": classify_endpoint(request.url)}
        self._network.append(entry)
        self._pending[request] = entry

    def _on_response(self, response):
        request = response.request
        if entry := self._pending.pop(request, None):
            entry["status"] = response.status
        if request.is_navigation_request():
            page = request.frame.page
            if page in self._tabs and request.frame == page.main_frame:
                self._tabs[page].response = response

    def _navigated(self, frame):
        if frame == frame.page.main_frame and (tab := self._tabs.get(frame.page)):
            tab.snapshot = None
            if tab.response and frame.url.split("#")[0] != tab.response.url.split("#")[0]:
                tab.response = None

    @staticmethod
    def _log(log, limit):
        return [item.copy() for item in list(log)[-limit:]] if limit > 0 else []

    def _target(self, target):
        target = self._resolve(target)
        return self.page.locator(target) if isinstance(target, str) else target

    def _resolve(self, target):
        if not isinstance(target, str) or not target.startswith("@e"):
            return target
        if self._tab.snapshot is None:
            raise ValueError("Call snapshot() before using element references")
        return resolve_ref(self.page, self._tab.snapshot, target)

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

    def _waits(self, milliseconds, selector, text, text_gone, url, timeout):
        # Yield one call at a time so async callers await it before the next deadline check.
        if timeout < 0 or (milliseconds is not None and milliseconds < 0):
            raise ValueError("Wait times must be nonnegative")
        if all(value is None for value in (selector, text, text_gone, url)):
            yield self.page.wait_for_timeout(1000 if milliseconds is None else milliseconds)
            return
        if milliseconds is not None:
            yield self.page.wait_for_timeout(milliseconds)
        deadline = time.monotonic() + timeout / 1000

        def remaining():
            return max(1, (deadline - time.monotonic()) * 1000) if timeout else 0

        if url is not None:
            def matches(current):
                return fnmatchcase(current, url) if "*" in url else url in current
            yield self.page.wait_for_url(matches, wait_until="commit", timeout=remaining())
        if selector is not None:
            yield self._target(selector).wait_for(timeout=remaining())
        if text is not None or text_gone is not None:
            yield self.page.wait_for_function("""([show, hide]) => {
                if (!document.body) return false;
                const content = document.body.innerText;
                return (show === null || content.includes(show)) && (hide === null || !content.includes(hide));
            }""", arg=[text, text_gone], timeout=remaining())

    def _element(self, ref, selector, annotate, full_page):
        if ref is None and selector is None:
            return None
        if ref is not None and selector is not None:
            raise ValueError("Choose either ref or selector")
        if annotate or full_page:
            raise ValueError("Element captures cannot use annotate or full_page")
        if ref is not None and not ref.startswith("@e"):
            raise ValueError("Expected a reference such as @e1")
        return self._target(ref if ref is not None else selector)

    def _document(self, snapshot, opts, png=None):
        response = self._tab.response
        url = self.page.url
        doc = build_document(snapshot, response.request.url if response else url, url,
                             response.status if response else 0, response.headers if response else {}, opts)
        if png is not None:
            doc["screenshot"] = base64.b64encode(png).decode("ascii")
        return doc


class CamouSession(_Session):
    def start(self) -> Self:
        if self.page is None:
            with ExitStack() as stack:
                browser = stack.enter_context(Camoucat(**self._launch))
                context = browser.new_context(storage_state=self._storage)
                stack.callback(context.close)
                self._attach(context, stack)
                self.page = context.new_page()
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

    def list_tabs(self):
        return [self._tab_info(page) for page in self._tabs]

    def new_tab(self, url=None):
        self.start()
        self.page = self.page.context.new_page()
        if url is not None:
            self.goto(url)
        return self._tab_info(self.page)

    def switch_tab(self, index: int):
        page = self._at(index)
        page.bring_to_front()
        self.page = page
        return self._tab_info(page)

    def close_tab(self, index: int | None = None):
        page = self.page if index is None else self._at(index)
        if len(self._tabs) == 1:
            self.new_tab()
        page.close()
        self.page.bring_to_front()
        return self._tab_info(self.page)

    def goto(self, url, wait_until="domcontentloaded", timeout=30000):
        self.start()
        self.page.goto(url, wait_until=wait_until, timeout=timeout)
        return self.page.url

    def snapshot(self, scope="body", interactive_only=False, timeout: int | None = None) -> SnapshotResult:
        self._tab.snapshot = take_snapshot(self.page, scope, interactive_only, timeout=timeout)
        return self._tab.snapshot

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

    def wait(self, milliseconds: int | None = None, selector: str | None = None, text: str | None = None,
             text_gone: str | None = None, url: str | None = None, timeout: int = 30000):
        for result in self._waits(milliseconds, selector, text, text_gone, url, timeout):
            if result is not None:
                result.dispose()

    def eval(self, script):
        return self._evaluate(script)

    def read(self, **kwargs):
        opts = _read_options(kwargs)
        raw = self.page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
        shot = opts["format_map"].get("screenshot")
        png = self.page.screenshot(full_page=bool(shot.get("fullPage")), caret="initial") if shot else None
        return self._document(raw, opts, png)

    def shot(self, path=None, annotate=False, full_page=False, ref=None, selector=None):
        element = self._element(ref, selector, annotate, full_page)
        if element is not None:
            return save_png(element.screenshot(caret="initial"), path)
        if annotate:
            return capture_annotated_screenshot(self.page, self._tab.snapshot or self.snapshot(), path, full_page)
        return save_png(self.page.screenshot(full_page=full_page, caret="initial"), path)

    def save_state(self, path):
        self.page.context.storage_state(path=path)
        return str(path)

    def network_log(self, limit=100):
        return self._log(self._network, limit)

    def console_log(self, limit=100):
        return self._log(self._console, limit)

    def act(self, actions: list[dict]) -> dict:
        """Run actions in order, preserving successful results on the first failure."""
        if not isinstance(actions, list):
            raise ValueError("Expected an array of actions")
        steps = []
        result = {"steps": steps, "completed": 0, "total": len(actions)}
        allowed = {"goto", "snapshot", "click", "fill", "press", "select", "hover", "scroll",
                   "wait", "eval", "read", "shot"}
        for index, action in enumerate(actions):
            try:
                if not isinstance(action, dict):
                    raise ValueError("Expected an action object")
                params = action.copy()
                kind = params.pop("type", None) or params.pop("action", None) or params.pop("method", None)
                method = "goto" if kind == "open" else kind
                if method not in allowed:
                    raise ValueError(f"Unknown action: {kind!r}")
                if "params" in params:
                    params = {**params.pop("params"), **params}
                if method in {"click", "fill", "press", "select", "hover"} and "target" not in params:
                    params["target"] = params.pop("ref", None) or params.pop("selector")
                if method == "wait" and "ms" in params:
                    params["milliseconds"] = params.pop("ms")
                if method == "eval" and "js" in params:
                    params["script"] = params.pop("js")
                value = getattr(self, method)(**params)
                if isinstance(value, SnapshotResult):
                    value = asdict(value)
                steps.append({"action": kind, "result": value})
                result["completed"] += 1
            except Exception as exc:
                result.update(step_index=index, error=f"step_index={index}: {type(exc).__name__}: {exc}")
                break
        return result


class AsyncCamouSession(_Session):
    async def start(self) -> Self:
        if self.page is None:
            async with AsyncExitStack() as stack:
                browser = await stack.enter_async_context(AsyncCamoucat(**self._launch))
                context = await browser.new_context(storage_state=self._storage)
                stack.push_async_callback(context.close)
                self._attach(context, stack)
                self.page = await context.new_page()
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

    async def list_tabs(self):
        return [self._tab_info(page) for page in self._tabs]

    async def new_tab(self, url=None):
        await self.start()
        self.page = await self.page.context.new_page()
        if url is not None:
            await self.goto(url)
        return self._tab_info(self.page)

    async def switch_tab(self, index: int):
        page = self._at(index)
        await page.bring_to_front()
        self.page = page
        return self._tab_info(page)

    async def close_tab(self, index: int | None = None):
        page = self.page if index is None else self._at(index)
        if len(self._tabs) == 1:
            await self.new_tab()
        await page.close()
        await self.page.bring_to_front()
        return self._tab_info(self.page)

    async def goto(self, url, wait_until="domcontentloaded", timeout=30000):
        await self.start()
        await self.page.goto(url, wait_until=wait_until, timeout=timeout)
        return self.page.url

    async def snapshot(self, scope="body", interactive_only=False, timeout: int | None = None) -> SnapshotResult:
        self._tab.snapshot = await async_take_snapshot(self.page, scope, interactive_only, timeout=timeout)
        return self._tab.snapshot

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

    async def wait(self, milliseconds: int | None = None, selector: str | None = None, text: str | None = None,
                   text_gone: str | None = None, url: str | None = None, timeout: int = 30000):
        for call in self._waits(milliseconds, selector, text, text_gone, url, timeout):
            result = await call
            if result is not None:
                await result.dispose()

    async def eval(self, script):
        return await self._evaluate(script)

    async def read(self, **kwargs: Any):
        opts = _read_options(kwargs)
        raw = await self.page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
        shot = opts["format_map"].get("screenshot")
        png = await self.page.screenshot(full_page=bool(shot.get("fullPage")), caret="initial") if shot else None
        return self._document(raw, opts, png)

    async def shot(self, path=None, annotate=False, full_page=False, ref=None, selector=None):
        element = self._element(ref, selector, annotate, full_page)
        if element is not None:
            return save_png(await element.screenshot(caret="initial"), path)
        if annotate:
            snapshot = self._tab.snapshot or await self.snapshot()
            return await async_capture_annotated_screenshot(self.page, snapshot, path, full_page)
        return save_png(await self.page.screenshot(full_page=full_page, caret="initial"), path)

    async def save_state(self, path):
        await self.page.context.storage_state(path=path)
        return str(path)

    async def network_log(self, limit=100):
        return self._log(self._network, limit)

    async def console_log(self, limit=100):
        return self._log(self._console, limit)
