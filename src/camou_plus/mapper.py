"""Combine sitemap entries and rendered anchors in discovery order."""

import asyncio
from typing import Any

from ._document import Document
from .scraper import async_scrape_url, scrape_url
from .utils.sitemap_parser import parse_sitemap
from .utils.url_filter import is_private_or_local_host, match_url_pattern, normalize_url, valid_url


class _Map:
    def __init__(self, root: str, options: Document):
        if not valid_url(root):
            raise ValueError(f"Invalid URL: {root}")
        self.root = root
        self.mode = options.get("sitemap", "skip" if options.get("ignore_sitemap") else "include")
        if self.mode not in {"include", "only", "skip"}:
            raise ValueError("sitemap must be 'include', 'only' or 'skip'")
        self.limit = options.get("limit", 100)
        self.private = options.get("allow_private_hosts", False)
        self.allowed = self.private or not is_private_or_local_host(root)
        self.options = options
        self.links: dict[str, Document] = {}

    def sitemap(self) -> None:
        if self.allowed and self.mode != "skip":
            urls = parse_sitemap(self.root, limit=self.limit * 5, allow_private_hosts=self.private,
                                 timeout=self.options.get("timeout", 15000) / 1000)
            self.add(dict.fromkeys(urls, ""))

    def add(self, links: dict[str, str]) -> None:
        filters = {k: self.options[k] for k in ("search", "allow_patterns", "ignore_patterns",
                                               "include_subdomains", "max_depth") if k in self.options}
        ignore_query = self.options.get("ignore_query_parameters", False)
        for url, title in links.items():
            if len(self.links) >= self.limit:
                break
            if not match_url_pattern(url, root_domain=self.root, **filters):
                continue
            key = normalize_url(url, ignore_query)
            entry = self.links.setdefault(key, {"url": key if ignore_query else url, "title": title})
            if title and not entry["title"]:
                entry["title"] = title

    def needs_browser(self) -> bool:
        return self.allowed and self.mode != "only" and len(self.links) < self.limit

    def result(self) -> Document:
        links = list(self.links.values())
        return {"success": True, "links": links if self.options.get("include_metadata") else [e["url"] for e in links]}


def map_domain(root_url: str, **kwargs: Any) -> Document:
    site = _Map(root_url, kwargs)
    site.sitemap()
    if site.needs_browser():
        doc = scrape_url(root_url, **{**kwargs, "formats": [], "_anchors": True})
        site.add(doc["_anchors"])
    return site.result()


async def async_map_domain(root_url: str, **kwargs: Any) -> Document:
    site = _Map(root_url, kwargs)
    await asyncio.to_thread(site.sitemap)
    if site.needs_browser():
        doc = await async_scrape_url(root_url, **{**kwargs, "formats": [], "_anchors": True})
        site.add(doc["_anchors"])
    return site.result()
