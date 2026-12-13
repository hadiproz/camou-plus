"""Read native ARIA snapshots and keep element references outside the page."""

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

ROLES = frozenset("link button textbox searchbox combobox checkbox radio switch tab menuitem "
                  "option slider spinbutton listbox".split())
_ITEM = re.compile(r'^([a-z]+)\b(?: ("(?:[^"\\]|\\.)*"))?((?: \[[^]]+\])*)(?=:|$)')


@dataclass(frozen=True)
class RefEntry:
    ref: str
    role: str
    name: str
    nth: int
    disabled: bool
    checked: bool | str | None
    expanded: bool | None
    frame_url: str


@dataclass
class SnapshotResult:
    url: str
    title: str
    tree: str
    refs: dict[str, RefEntry]
    created_at: float
    scope: str = "body"


def _parse(raw: str, url: str, title: str, scope: str, interactive_only: bool) -> SnapshotResult:
    lines = []
    refs = {}
    named = Counter()
    totals = Counter()
    for line in raw.splitlines():
        item = line.lstrip()
        key = item.removeprefix("- ")
        # Playwright single-quotes YAML keys containing punctuation like ': ' or ' #'.
        if quoted_key := re.match(r"^'((?:[^']|'')*)'(?=:|$)", key):
            key = quoted_key[1].replace("''", "'")
        match = _ITEM.match(key) if item.startswith("- ") else None
        if not match or match[1] not in ROLES:
            if not interactive_only:
                lines.append(line)
            continue
        role, quoted, flags = match.groups()
        name = json.loads(quoted) if quoted else ""
        # A role-only locator includes named siblings as well.
        nth = named[role, name] if name else totals[role]
        named[role, name] += 1
        totals[role] += 1
        ref = f"@e{len(refs) + 1}"
        checked = "mixed" if "[checked=mixed]" in flags else "[checked]" in flags
        refs[ref] = RefEntry(ref, role, name, nth, "[disabled]" in flags,
                             checked if role in {"checkbox", "radio", "switch"} else None,
                             True if "[expanded]" in flags else None, url)
        lines.append(f"{item if interactive_only else line} [ref={ref}]")
    return SnapshotResult(url, title, "\n".join(lines), refs, time.time(), scope)


def take_snapshot(page: Any, scope: str = "body", interactive_only: bool = False) -> SnapshotResult:
    raw = page.locator(scope).aria_snapshot()
    return _parse(raw, page.url, page.title(), scope, interactive_only)


async def async_take_snapshot(page: Any, scope: str = "body", interactive_only: bool = False) -> SnapshotResult:
    raw = await page.locator(scope).aria_snapshot()
    return _parse(raw, page.url, await page.title(), scope, interactive_only)


def resolve_ref(page: Any, snapshot: SnapshotResult, ref: str) -> Any:
    if ref not in snapshot.refs:
        raise KeyError(f"Unknown reference {ref!r} in the latest snapshot")
    entry = snapshot.refs[ref]
    options = {"name": entry.name, "exact": True} if entry.name else {}
    locator = page.get_by_role(entry.role, **options)
    if snapshot.scope != "body":
        root = page.locator(snapshot.scope)
        locator = locator.and_(root.or_(root.locator("*")))
    return locator.nth(entry.nth)
