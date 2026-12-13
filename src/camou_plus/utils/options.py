"""Shared validation, retry policy and presentation options."""

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

T = TypeVar("T")
SUPPORTED_FORMATS = {"markdown", "html", "rawHtml", "links", "images", "summary", "highlights",
                     "json", "attributes", "screenshot"}
_ACTIONS = {"wait", "click", "write", "fill", "press", "select", "selectOption", "hover", "scroll",
            "screenshot", "scrape", "executeJavascript", "executeJs", "eval"}
_PERMANENT = re.compile(r"Invalid URL|Unknown action type|Unsupported format|not supported|"
                        r"NS_ERROR_UNKNOWN_HOST|schema mapping object", re.I)


def normalize_formats(formats: list[str | dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if formats is None:
        formats = ["markdown"]
    for raw in formats:
        if isinstance(raw, str):
            spec: dict[str, Any] = {"type": raw}
        elif isinstance(raw, dict):
            spec = raw.copy()
        else:
            raise ValueError(f"Invalid format entry: {raw!r}")
        kind = spec.get("type")
        if kind in ("screenshot@fullPage", "fullPageScreenshot"):
            kind = "screenshot"
            spec.update(type=kind, fullPage=True)
        if kind == "pdf":
            raise ValueError("pdf format is not supported")
        if not isinstance(kind, str) or kind not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported format {kind!r}")
        prev = out.get(kind, {})
        if prev.get("fullPage"):
            spec["fullPage"] = True
        out[kind] = prev | spec
    if "attributes" in out:
        selectors = out["attributes"].get("selectors")
        if not isinstance(selectors, list) or not selectors or not all(
            isinstance(s, dict) and s.get("selector") and s.get("attribute") for s in selectors
        ):
            raise ValueError("attributes format requires a non-empty selectors list with selector and attribute")
    return out


def validate_actions(actions: list[dict[str, Any]] | None = None, timeout: int = 30000,
                     wait_for: int = 0) -> bool:
    if actions is not None and not isinstance(actions, list):
        raise ValueError("actions must be a list")
    if actions and len(actions) > 50:
        raise ValueError("Too many actions (max 50)")
    total = wait_for
    for action in actions or []:
        if not isinstance(action, dict):
            raise ValueError("actions must contain dictionaries")
        kind = action.get("type") or action.get("action")
        if kind == "pdf":
            raise ValueError("pdf action is not supported")
        if kind not in _ACTIONS:
            raise ValueError(f"Unknown action type: {kind}")
        if kind == "wait":
            ms = action.get("milliseconds", action.get("ms"))
            if ms is not None and action.get("selector"):
                raise ValueError("wait action accepts milliseconds or selector, not both")
            if ms is not None and int(ms) < 0:
                raise ValueError("wait must be nonnegative")
            total += int(ms) if ms is not None else 1000
    if total > 60000:
        raise ValueError("Total wait time exceeds the 60000ms limit")
    if wait_for < 0 or wait_for > timeout / 2:
        raise ValueError("wait_for must be nonnegative and must not exceed half of timeout")
    return True


def headers_from_location(location: dict[str, Any] | None,
                          existing: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(existing or {})
    location = location or {}
    languages = location.get("languages")
    if languages:
        headers["Accept-Language"] = ", ".join(
            lang if not i else f"{lang};q={max(0.1, 1 - i * 0.1):.1f}" for i, lang in enumerate(languages))
    elif location.get("country"):
        headers["Accept-Language"] = f"en-{str(location['country']).upper()},en;q=0.9"
    return headers


def should_retry(exc: Exception) -> bool:
    return not isinstance(exc, (ValueError, TypeError)) and not _PERMANENT.search(str(exc))


def with_retries(fn: Callable[[], T], retries: int = 2, delay: float = 0.5) -> T:
    for attempt in range(max(0, retries)):
        try:
            return fn()
        except Exception as exc:
            if not should_retry(exc):
                raise
            time.sleep(delay * (attempt + 1))
    return fn()


async def with_retries_async(fn: Callable[[], Awaitable[T]], retries: int = 2, delay: float = 0.5) -> T:
    for attempt in range(max(0, retries)):
        try:
            return await fn()
        except Exception as exc:
            if not should_retry(exc):
                raise
            await asyncio.sleep(delay * (attempt + 1))
    return await fn()


def summarize_markdown(markdown: str | None, max_chars: int = 800) -> str:
    if not markdown or max_chars <= 0:
        return ""
    paragraphs = [" ".join(p.split()) for p in markdown.split("\n\n")]
    prose = [p for p in paragraphs if len(p) > 60 and not p.startswith(("#", "|", "- ", "> SECURITY"))]
    return (" ".join(prose) or markdown)[:max_chars].strip()
