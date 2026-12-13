"""Camoucat capture and crawling SDK with project-local storage."""

from importlib import import_module

from .paths import get_paths

__version__ = "0.1.0"
_MODULES = {
    "camoucore.camoucat": ("Camoucat", "AsyncCamoucat"),
    ".scraper": ("scrape_url", "async_scrape_url"),
    ".mapper": ("map_domain", "async_map_domain"),
    ".crawler": ("batch_scrape", "async_batch_scrape", "crawl_site", "async_crawl_site"),
    ".extractor": ("extract_data", "async_extract_data", "extract_table", "async_extract_table"),
    ".searcher": ("search_and_scrape", "async_search_and_scrape"),
    ".frontier": ("SqliteFrontier",),
    ".agentic": ("RefEntry", "SnapshotResult", "take_snapshot", "async_take_snapshot", "resolve_ref",
                 "HealingStore", "click_with_healing", "async_click_with_healing", "fill_with_healing",
                 "async_fill_with_healing", "capture_annotated_screenshot", "async_capture_annotated_screenshot",
                 "CamouSession", "AsyncCamouSession", "DaemonClient", "start_session_daemon", "list_sessions",
                 "stop_session", "stop_all_sessions"),
    ".utils.bot_block": ("detect_bot_block",),
    ".utils.html_to_markdown": ("redact_pii", "extract_highlights"),
}
_EXPORTS = {name: module for module, names in _MODULES.items() for name in names}
__all__ = ["__version__", "get_paths", *_EXPORTS]


def __getattr__(name: str):
    # Keep --version and doctor usable even if a browser dependency is missing.
    if name in _EXPORTS:
        value = getattr(import_module(_EXPORTS[name], __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(name)
