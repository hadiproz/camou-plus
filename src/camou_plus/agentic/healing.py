"""Recover missing controls from page-local structural fingerprints."""

import json
import sqlite3
import time
from contextlib import AbstractContextManager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from ..paths import get_paths
from .snapshot import ROLES


class HealingStore(AbstractContextManager):
    def __init__(self, path: str | Path | None = None, ttl_seconds: float = 14 * 86400):
        self.path = Path(path or get_paths()["cache"] / "healing.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = ttl_seconds
        self._db = sqlite3.connect(self.path, isolation_level=None)
        self._db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS fingerprints (
                key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS fingerprint_age ON fingerprints(updated_at);
        """)
        self.prune_expired()

    def prune_expired(self) -> int:
        count = self._db.execute("DELETE FROM fingerprints WHERE updated_at <= ?",
                                 (time.time() - self.ttl_seconds,)).rowcount
        if count:
            self._db.execute("VACUUM")
        return count

    def get(self, key: str) -> dict | None:
        row = self._db.execute("SELECT fingerprint FROM fingerprints WHERE key=? AND updated_at > ?",
                               (key, time.time() - self.ttl_seconds)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, fingerprint: dict) -> None:
        self._db.execute("INSERT OR REPLACE INTO fingerprints VALUES (?, ?, ?)",
                         (key, json.dumps(fingerprint), time.time()))

    def close(self) -> None:
        self._db.close()

    def __exit__(self, *exc: object) -> None:
        self.close()


# Never persist form values. Capture controls before acting, since a click can navigate away.
_FINGERPRINT = r"""el => {
    const clean = s => (s || '').trim().replace(/\s+/g, ' ').slice(0, 256);
    const attr = k => clean(el.getAttribute(k));
    const tag = el.localName;
    const inputs = {checkbox:'checkbox', radio:'radio', range:'slider', number:'spinbutton',
                    search:'searchbox', submit:'button', reset:'button', button:'button'};
    const roles = {a:'link', button:'button', textarea:'textbox',
                   select:el.multiple ? 'listbox':'combobox', option:'option',
                   input:inputs[el.type] || 'textbox'};
    const role = attr('role') || roles[tag] || (el.isContentEditable ? 'textbox':'');
    const text = el.isContentEditable || ['input','textarea','select'].includes(tag)
        ? '' : clean(el.innerText);
    const aria_label = attr('aria-label'), placeholder = attr('placeholder');
    const labelled = attr('aria-labelledby').split(' ').map(id => document.getElementById(id)?.innerText);
    const label = clean(Array.from(el.labels || [], l => l.innerText).join(' '));
    const name = clean(labelled.join(' ')) || aria_label || label || text || placeholder || attr('name');
    return {tag, role, name, text, aria_label, placeholder, href_path:el.pathname || '',
            parent_tag:el.parentElement?.localName || '', classes:Array.from(el.classList).sort()};
}"""
_PRIMARY = f"els => els.length === 1 ? ({_FINGERPRINT})(els[0]) : null"
_CONTROLS = "a[href],button,input:not([type=hidden]),textarea,select,option,[contenteditable=true],[role]"
_CANDIDATES = """(els, fill) => {
    const fingerprint = """ + _FINGERPRINT + """;
    return els.flatMap((el, index) => {
        if (el.matches('html,body,:disabled,[aria-disabled=true]') || !el.getClientRects().length ||
            getComputedStyle(el).visibility !== 'visible') return [];
        if (fill && !(el.isContentEditable || el.matches('input:not([readonly]),textarea:not([readonly])')))
            return [];
        return [{index, data:fingerprint(el)}];
    });
}"""


def _score(data: dict, saved: dict, hint: dict) -> float:
    if data["role"] not in ROLES:
        return 0.0
    if hint.get("role") and data["role"] != hint["role"]:
        return 0.0
    if hint.get("tag") and data["tag"] != hint["tag"]:
        return 0.0
    for key in ("text", "label"):
        if hint.get(key) and hint[key].casefold() not in {
            data[k].casefold() for k in ("text", "name", "aria_label", "placeholder")
        }:
            return 0.0
    if hint.get("text") or hint.get("label"):
        return 1.0
    if not saved:
        return 0.8 if hint.get("role") and hint.get("tag") else 0.0
    if saved["role"] and saved["role"] != data["role"]:
        return 0.0
    weights = {"role": 4, "tag": 2, "name": 8, "text": 5, "aria_label": 5, "placeholder": 4,
               "href_path": 6, "parent_tag": 1, "classes": 1}
    total = sum(weight for key, weight in weights.items() if saved[key])
    matched = sum(weight for key, weight in weights.items() if saved[key] and data[key] == saved[key])
    return matched / total if total else 0.0


def _winner(candidates: list, saved: dict, hint: dict, threshold: float, fill: bool):
    best, second, winner = 0.0, 0.0, None
    for item in candidates:
        data = item["data"]
        if fill and data["role"] not in {"textbox", "searchbox", "combobox", "spinbutton"}:
            continue
        score = _score(data, saved, hint)
        if score > best:
            second, best, winner = best, score, item
        else:
            second = max(second, score)
    if winner and best >= threshold and best - second >= 0.05:
        return winner, best
    return None


def _key(page, target, fill):
    url = urlsplit(page.url)
    return json.dumps([url.scheme, url.netloc, url.path, str(target), fill])


def _result(store, key, data, healed=False, confidence=1.0):
    if store is not None and data:
        store.put(key, data)
    return {"healed": healed, "confidence": confidence, "matched_role": (data or {}).get("role"),
            "matched_tag": (data or {}).get("tag")}


def _act(locator, text, timeout):
    return locator.click(timeout=timeout) if text is None else locator.fill(text, timeout=timeout)


def _perform(page, target, text, store=None, hint=None, *, timeout=None, threshold=0.75):
    fill = text is not None
    locator = page.locator(target) if isinstance(target, str) else target
    key = _key(page, target, fill)
    data = locator.evaluate_all(_PRIMARY)
    try:
        _act(locator, text, timeout)
    except PlaywrightTimeout:
        saved = store.get(key) if store is not None else None
        if data or not (saved or hint):
            raise
        controls = page.locator(_CONTROLS)
        match = _winner(controls.evaluate_all(_CANDIDATES, fill), saved, hint or {}, threshold, fill)
        if not match:
            raise
        candidate, score = match
        replacement = controls.nth(candidate["index"])
        if replacement.evaluate_all(_PRIMARY) != candidate["data"]:
            raise
        _act(replacement, text, timeout)
        return _result(store, key, candidate["data"], True, score)
    if data is None and store is not None:
        with suppress(PlaywrightError):
            data = locator.evaluate_all(_PRIMARY)
    return _result(store, key, data)


async def _async_perform(page, target, text, store=None, hint=None, *, timeout=None, threshold=0.75):
    fill = text is not None
    locator = page.locator(target) if isinstance(target, str) else target
    key = _key(page, target, fill)
    data = await locator.evaluate_all(_PRIMARY)
    try:
        await _act(locator, text, timeout)
    except PlaywrightTimeout:
        saved = store.get(key) if store is not None else None
        if data or not (saved or hint):
            raise
        controls = page.locator(_CONTROLS)
        match = _winner(await controls.evaluate_all(_CANDIDATES, fill), saved, hint or {}, threshold, fill)
        if not match:
            raise
        candidate, score = match
        replacement = controls.nth(candidate["index"])
        if await replacement.evaluate_all(_PRIMARY) != candidate["data"]:
            raise
        await _act(replacement, text, timeout)
        return _result(store, key, candidate["data"], True, score)
    if data is None and store is not None:
        with suppress(PlaywrightError):
            data = await locator.evaluate_all(_PRIMARY)
    return _result(store, key, data)


def click_with_healing(page, target, store=None, hint=None, **options) -> dict:
    return _perform(page, target, None, store, hint, **options)


def fill_with_healing(page, target, text: str, store=None, hint=None, **options) -> dict:
    return _perform(page, target, text, store, hint, **options)


async def async_click_with_healing(page, target, store=None, hint=None, **options) -> dict:
    return await _async_perform(page, target, None, store, hint, **options)


async def async_fill_with_healing(page, target, text: str, store=None, hint=None, **options) -> dict:
    return await _async_perform(page, target, text, store, hint, **options)
