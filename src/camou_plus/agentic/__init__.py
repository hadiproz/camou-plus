"""Read-only page inspection, browser interactions and local sessions."""

from .annotate import async_capture_annotated_screenshot, capture_annotated_screenshot
from .daemon import DaemonClient, list_sessions, start_session_daemon, stop_all_sessions, stop_session
from .healing import (HealingStore, async_click_with_healing, async_fill_with_healing,
                      click_with_healing, fill_with_healing)
from .session import AsyncCamouSession, CamouSession
from .snapshot import RefEntry, SnapshotResult, async_take_snapshot, resolve_ref, take_snapshot

__all__ = [
    "RefEntry", "SnapshotResult", "take_snapshot", "async_take_snapshot", "resolve_ref",
    "HealingStore", "click_with_healing", "async_click_with_healing", "fill_with_healing",
    "async_fill_with_healing", "capture_annotated_screenshot", "async_capture_annotated_screenshot",
    "CamouSession", "AsyncCamouSession", "DaemonClient", "start_session_daemon", "list_sessions",
    "stop_session", "stop_all_sessions",
]
