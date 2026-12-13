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
    frame_index: int = 0
    frame_name: str = ""


@dataclass
class SnapshotResult:
    url: str
    title: str
    tree: str
    refs: dict[str, RefEntry]
    created_at: float
    scope: str = "body"


def _parse_frame(
    raw: str,
    frame_url: str,
    frame_index: int,
    frame_name: str,
    interactive_only: bool,
    refs: dict[str, RefEntry],
    indent: str = "",
) -> list[str]:
    lines: list[str] = []
    named: Counter[tuple[str, str]] = Counter()
    totals: Counter[str] = Counter()
    for line in raw.splitlines():
        item = line.lstrip()
        key = item.removeprefix("- ")
        # Playwright single-quotes YAML keys containing punctuation like ': ' or ' #'.
        if quoted_key := re.match(r"^'((?:[^']|'')*)'(?=:|$)", key):
            key = quoted_key[1].replace("''", "'")
        match = _ITEM.match(key) if item.startswith("- ") else None
        if not match or match[1] not in ROLES:
            if not interactive_only:
                lines.append(f"{indent}{line}")
            continue
        role, quoted, flags = match.groups()
        name = json.loads(quoted) if quoted else ""
        # A role-only locator includes named siblings as well.
        nth = named[role, name] if name else totals[role]
        named[role, name] += 1
        totals[role] += 1
        ref = f"@e{len(refs) + 1}"
        checked = "mixed" if "[checked=mixed]" in flags else "[checked]" in flags
        refs[ref] = RefEntry(
            ref,
            role,
            name,
            nth,
            "[disabled]" in flags,
            checked if role in {"checkbox", "radio", "switch"} else None,
            True if "[expanded]" in flags else None,
            frame_url,
            frame_index,
            frame_name,
        )
        prefix = f"{indent}{item}" if interactive_only else f"{indent}{line}"
        lines.append(f"{prefix} [ref={ref}]")
    return lines


def _parse(
    raw: str,
    url: str,
    title: str,
    scope: str,
    interactive_only: bool,
    child_frames: list[tuple[int, str, str, str]] | None = None,
) -> SnapshotResult:
    refs: dict[str, RefEntry] = {}
    lines = _parse_frame(raw, url, 0, "", interactive_only, refs)
    for frame_index, frame_url, frame_name, child_raw in child_frames or ():
        child_lines = _parse_frame(
            child_raw, frame_url, frame_index, frame_name, interactive_only, refs, indent="  "
        )
        if child_lines:
            label = f' name="{frame_name}"' if frame_name else ""
            lines.append(f'- iframe [frame={frame_index}{label} url="{frame_url}"]:')
            lines.extend(child_lines)
    return SnapshotResult(url, title, "\n".join(lines), refs, time.time(), scope)


def take_snapshot(
    page: Any,
    scope: str = "body",
    interactive_only: bool = False,
    timeout: int | None = None,
) -> SnapshotResult:
    kwargs = {"timeout": timeout} if timeout is not None else {}
    raw = page.locator(scope).aria_snapshot(**kwargs)
    child_frames: list[tuple[int, str, str, str]] = []
    if scope == "body":
        child_timeout = min(timeout, 2000) if timeout is not None else 2000
        for idx, frame in enumerate(getattr(page, "frames", [])):
            if idx == 0 or frame.is_detached():
                continue
            try:
                child_raw = frame.locator("body").aria_snapshot(timeout=child_timeout)
            except Exception:
                continue
            if child_raw and child_raw.strip():
                child_frames.append((idx, frame.url or "", frame.name or "", child_raw))
    return _parse(raw, page.url, page.title(), scope, interactive_only, child_frames)


async def async_take_snapshot(
    page: Any,
    scope: str = "body",
    interactive_only: bool = False,
    timeout: int | None = None,
) -> SnapshotResult:
    kwargs = {"timeout": timeout} if timeout is not None else {}
    raw = await page.locator(scope).aria_snapshot(**kwargs)
    child_frames: list[tuple[int, str, str, str]] = []
    if scope == "body":
        child_timeout = min(timeout, 2000) if timeout is not None else 2000
        for idx, frame in enumerate(getattr(page, "frames", [])):
            if idx == 0 or frame.is_detached():
                continue
            try:
                child_raw = await frame.locator("body").aria_snapshot(timeout=child_timeout)
            except Exception:
                continue
            if child_raw and child_raw.strip():
                child_frames.append((idx, frame.url or "", frame.name or "", child_raw))
    return _parse(raw, page.url, await page.title(), scope, interactive_only, child_frames)


def _resolve_frame(page: Any, entry: RefEntry) -> Any:
    if entry.frame_index == 0:
        return page
    frames = list(getattr(page, "frames", []))
    if 0 < entry.frame_index < len(frames):
        cand = frames[entry.frame_index]
        if not cand.is_detached() and (
            not entry.frame_url or cand.url == entry.frame_url or (entry.frame_name and cand.name == entry.frame_name)
        ):
            return cand
    for cand in frames[1:]:
        if cand.is_detached():
            continue
        if entry.frame_name and cand.name == entry.frame_name:
            return cand
        if entry.frame_url and cand.url == entry.frame_url:
            return cand
    raise LookupError(f"Frame {entry.frame_index} ({entry.frame_url!r}) for {entry.ref!r} is no longer attached")


def resolve_ref(page: Any, snapshot: SnapshotResult, ref: str) -> Any:
    if ref not in snapshot.refs:
        raise KeyError(f"Unknown reference {ref!r} in the latest snapshot")
    entry = snapshot.refs[ref]
    options = {"name": entry.name, "exact": True} if entry.name else {}
    target = _resolve_frame(page, entry)
    locator = target.get_by_role(entry.role, **options)
    if entry.frame_index == 0 and snapshot.scope != "body":
        root = page.locator(snapshot.scope)
        locator = locator.and_(root.or_(root.locator("*")))
    return locator.nth(entry.nth)
