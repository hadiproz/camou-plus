"""Synchronous and asynchronous page capture with a shared offline renderer."""

import asyncio
import base64
from contextlib import nullcontext
from typing import Any
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from camoucore.camoucat import AsyncCamoucat, Camoucat

from ._document import Document, build_document
from .utils.options import (headers_from_location, normalize_formats, validate_actions,
                            with_retries, with_retries_async)
from .utils.sanitize import SNAPSHOT_SCRIPT, normalize_mode
from .utils.url_filter import valid_url

_LOCKS: WeakKeyDictionary[Any, asyncio.Lock] = WeakKeyDictionary()


def _origin(url: str) -> tuple[str, str | None, int]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def _route_headers(page: Any, url: str, opts: Document, *, asynchronous: bool = False) -> Any:
    """Apply caller headers only to the requested origin, one redirect hop at a time."""
    origin = _origin(url)

    def handle(route: Any) -> None:
        if _origin(route.request.url) != origin:
            route.continue_()
            return
        response = route.fetch(headers=opts["headers"], max_redirects=0, timeout=opts["timeout"])
        route.fulfill(response=response)

    async def handle_async(route: Any) -> None:
        if _origin(route.request.url) != origin:
            await route.continue_()
            return
        response = await route.fetch(headers=opts["headers"], max_redirects=0, timeout=opts["timeout"])
        await route.fulfill(response=response)

    return page.route("**/*", handle_async if asynchronous else handle)


def _browser(opts: Document, *, asynchronous: bool = False) -> Any:
    if opts.get("browser") is not None:
        return nullcontext(opts["browser"])
    factory = AsyncCamoucat if asynchronous else Camoucat
    return factory(headless=opts.get("headless", True))


def _options(url: str, kwargs: Document) -> Document:
    if not valid_url(url):
        raise ValueError(f"Invalid URL: {url}")
    opts = {"timeout": 30000, "wait_for": 0, "wait_until": "domcontentloaded", **kwargs}
    validate_actions(opts.get("actions"), opts["timeout"], opts["wait_for"])
    opts["format_map"] = normalize_formats(opts.get("formats", ["markdown", "html"]))
    opts["mode"] = normalize_mode(opts.get("sanitize_for_ai"))
    opts["headers"] = headers_from_location(opts.get("location"), opts.get("headers"))
    return opts


def _actions(opts: Document) -> list[Document]:
    steps = list(opts.get("actions") or [])
    if selector := opts.get("wait_for_selector"):
        steps.append({"type": "wait", "selector": selector})
    if opts["wait_for"]:
        steps.append({"type": "wait", "ms": opts["wait_for"]})
    return steps


def _perform(page: Any, kind: str, action: Document, opts: Document) -> Any:
    """Return the page method's value (or awaitable for an async page)."""
    selector = action.get("selector") or action.get("target")
    if kind == "wait":
        if selector:
            return page.wait_for_selector(selector, timeout=action.get("timeout", opts["timeout"]),
                                          state=action.get("state", "attached"))
        return page.wait_for_timeout(int(action.get("milliseconds", action.get("ms", 1000))))
    if kind == "click":
        return page.click(selector)
    if kind == "hover":
        return page.hover(selector)
    if kind in {"write", "fill"}:
        return page.fill(selector, action.get("text", action.get("value", "")))
    if kind == "press":
        return page.keyboard.press(action.get("key", "Enter"))
    if kind in {"select", "selectOption"}:
        if "label" in action:
            return page.select_option(selector, label=action["label"])
        return page.select_option(selector, action["value"])
    if kind == "scroll":
        script = {"bottom": "scrollTo(0,document.body.scrollHeight)", "top": "scrollTo(0,0)",
                  "up": "scrollBy(0,-innerHeight)"}.get(action.get("direction"), "scrollBy(0,innerHeight)")
        return page.evaluate(script)
    if kind == "screenshot":
        return page.screenshot(full_page=bool(action.get("fullPage")))
    if kind == "scrape":
        return page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
    return page.evaluate(action.get("script") or action.get("expr"))


def _record(out: Document, kind: str, value: Any, url: str, opts: Document) -> None:
    if kind == "screenshot":
        out["screenshots"].append(base64.b64encode(value).decode("ascii"))
    elif kind == "scrape":
        capture = build_document(value, url, url, 0, {}, {**opts, "format_map": {"markdown": {}, "html": {}}})
        out["scrapes"].append({"url": url, "html": capture["html"], "markdown": capture["markdown"]})
    elif kind in {"executeJavascript", "executeJs", "eval"}:
        out["javascriptReturns"].append({"type": type(value).__name__, "value": value})


def _result(snapshot: Document, url: str, page: Any, response: Any, opts: Document,
            actions: Document, shot: bytes | None) -> Document:
    doc = build_document(snapshot, url, page.url, response.status if response else 0,
                         response.headers if response else {}, opts)
    if shot is not None:
        doc["screenshot"] = base64.b64encode(shot).decode("ascii")
    if opts.get("actions"):
        doc["actions"] = actions
    return doc


def _full_page(opts: Document) -> bool:
    return bool(opts.get("full_page_screenshot") or opts["format_map"]["screenshot"].get("fullPage"))


def scrape_url(url: str, **kwargs: Any) -> Document:
    """Capture one URL, optionally reusing a caller-owned browser."""
    opts = _options(url, kwargs)

    def capture() -> Document:
        page = browser.new_page(storage_state=opts["storage_state"]) if opts.get("storage_state") else browser.new_page()
        try:
            page.set_default_timeout(opts["timeout"])
            if opts["headers"]:
                _route_headers(page, url, opts)
            response = page.goto(url, wait_until=opts["wait_until"], timeout=opts["timeout"])
            out = {"screenshots": [], "scrapes": [], "javascriptReturns": [], "pdfs": []}
            for action in _actions(opts):
                kind = action.get("type") or action["action"]
                _record(out, kind, _perform(page, kind, action, opts), page.url, opts)
            try:
                snapshot = page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
            except Exception:
                snapshot = {"html": page.content()}
            shot = page.screenshot(full_page=_full_page(opts)) if "screenshot" in opts["format_map"] else None
            return _result(snapshot, url, page, response, opts, out, shot)
        finally:
            page.close()

    with _browser(opts) as browser:
        return with_retries(capture, opts.get("retries", 2))


async def async_scrape_url(url: str, **kwargs: Any) -> Document:
    """Serialize page creation and teardown while allowing concurrent navigation."""
    opts = _options(url, kwargs)

    async def capture() -> Document:
        async with lock:
            page = await browser.new_page()
        try:
            page.set_default_timeout(opts["timeout"])
            if opts["headers"]:
                await _route_headers(page, url, opts, asynchronous=True)
            response = await page.goto(url, wait_until=opts["wait_until"], timeout=opts["timeout"])
            out = {"screenshots": [], "scrapes": [], "javascriptReturns": [], "pdfs": []}
            for action in _actions(opts):
                kind = action.get("type") or action["action"]
                _record(out, kind, await _perform(page, kind, action, opts), page.url, opts)
            try:
                snapshot = await page.evaluate(SNAPSHOT_SCRIPT, opts["mode"] != "off")
            except Exception:
                snapshot = {"html": await page.content()}
            shot = None
            if "screenshot" in opts["format_map"]:
                shot = await page.screenshot(full_page=_full_page(opts))
            return _result(snapshot, url, page, response, opts, out, shot)
        finally:
            async with lock:
                await page.close()

    async with _browser(opts, asynchronous=True) as browser:
        lock = _LOCKS.setdefault(browser, asyncio.Lock())
        return await with_retries_async(capture, opts.get("retries", 2))
