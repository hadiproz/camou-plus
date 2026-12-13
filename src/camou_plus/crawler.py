"""Ordered batch capture and streaming, resumable crawls."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

from ._document import Document
from .frontier import Lease, SqliteFrontier
from .scraper import _browser, async_scrape_url, scrape_url
from .utils.content_filter import score_url_bm25
from .utils.url_filter import match_url_pattern, normalize_url, valid_url


class BatchResults(list[Document]):
    def __init__(self, urls: list[str], ignore_invalid_urls: bool):
        super().__init__()
        self.invalid_urls = [url for url in urls if not valid_url(url)]
        if self.invalid_urls and not ignore_invalid_urls:
            raise ValueError(f"Invalid URL(s): {self.invalid_urls[:3]}")


def _failure(url: str, exc: Exception) -> Document:
    return {"success": False, "error": str(exc), "metadata": {"sourceURL": url, "statusCode": 0}}


def batch_scrape(urls: list[str], concurrency: int = 4, ignore_invalid_urls: bool = False,
                 on_progress: Callable[[Document], None] | None = None, **opts: Any) -> BatchResults:
    """Use the sync browser on its owning thread. Use async_batch_scrape for concurrency."""
    results = BatchResults(urls, ignore_invalid_urls)
    if not urls:
        return results
    with _browser(opts) as browser:
        opts["browser"] = browser
        for url in urls:
            try:
                results.append(scrape_url(url, **opts))
            except Exception as exc:
                results.append(_failure(url, exc))
            if on_progress:
                on_progress({"completed": len(results), "total": len(urls), "url": url})
    return results


async def async_batch_scrape(urls: list[str], concurrency: int = 4, ignore_invalid_urls: bool = False,
                             on_progress: Callable[[Document], None] | None = None, **opts: Any) -> BatchResults:
    results = BatchResults(urls, ignore_invalid_urls)
    if not urls:
        return results
    if concurrency < 1:
        raise ValueError("concurrency must be positive")
    slots = asyncio.Semaphore(concurrency)
    completed = 0

    async def worker(url: str) -> Document:
        nonlocal completed
        async with slots:
            try:
                doc = await async_scrape_url(url, **opts)
            except Exception as exc:
                doc = _failure(url, exc)
            completed += 1
            if on_progress:
                on_progress({"completed": completed, "total": len(urls), "url": url})
            return doc

    async with _browser(opts, asynchronous=True) as browser:
        opts["browser"] = browser
        results.extend(await asyncio.gather(*(worker(url) for url in urls)))
    return results


class _Crawl:
    def __init__(self, start: str, queue: SqliteFrontier, resume: bool, query: str | None, opts: Document):
        if not valid_url(start):
            raise ValueError(f"Invalid URL: {start}")
        self.queue = queue
        self.query = query
        self.max_depth = opts.get("max_depth", 2)
        self.delay = opts.get("delay", 0) / 1000
        self.ignore_query = opts.get("ignore_query_parameters", False)
        self.filters = dict(root_domain=None if opts.get("allow_external_links") else start,
                            include_subdomains=opts.get("include_subdomains", False),
                            allow_patterns=opts.get("allow_patterns"), ignore_patterns=opts.get("ignore_patterns"))
        self.scrape = {"formats": ["markdown"], **opts, **(opts.get("scrape_options") or {}), "_anchors": True}
        queue.restart(resume=resume)
        queue.enqueue(start, key=normalize_url(start, self.ignore_query))
        stats = queue.stats()
        self.remaining = opts.get("limit", 50) - stats["acknowledged"] - stats["failed"]

    def next_item(self) -> Lease | None:
        if self.remaining <= 0:
            return None
        self.remaining -= 1
        return self.queue.lease_next()

    def finish(self, item: Lease, doc: Document) -> Document:
        url, depth = item["url"], item["depth"]
        doc["metadata"]["depth"] = depth
        links = doc.pop("_anchors", {})
        if not doc["success"]:
            self.queue.fail(url, doc["error"])
            return doc
        if depth < self.max_depth and not doc["metadata"]["botBlock"]["blocked"]:
            for link, anchor in links.items():
                if match_url_pattern(link, **self.filters):
                    score = score_url_bm25(link, anchor, self.query) if self.query else 0.0
                    self.queue.enqueue(link, depth + 1, score, key=normalize_url(link, self.ignore_query))
        # Persist children before acknowledging the parent, including on early generator close.
        self.queue.commit(url)
        self.queue.ack(url)
        return doc


def crawl_site(start_url: str, *, frontier_db: str | Path | None = None, resume: bool = False,
               query: str | None = None, **kwargs: Any) -> Iterator[Document]:
    """Yield pages in priority order. The limit includes results from resumed runs."""
    with SqliteFrontier(frontier_db or ":memory:") as queue:
        crawl = _Crawl(start_url, queue, resume, query, kwargs)
        with _browser(crawl.scrape) as browser:
            crawl.scrape["browser"] = browser
            while item := crawl.next_item():
                try:
                    doc = scrape_url(item["url"], **crawl.scrape)
                except Exception as exc:
                    doc = _failure(item["url"], exc)
                yield crawl.finish(item, doc)
                if crawl.delay and crawl.remaining and queue.stats()["pending"]:
                    time.sleep(crawl.delay)


async def async_crawl_site(start_url: str, *, frontier_db: str | Path | None = None, resume: bool = False,
                           query: str | None = None, **kwargs: Any) -> AsyncIterator[Document]:
    with SqliteFrontier(frontier_db or ":memory:") as queue:
        crawl = _Crawl(start_url, queue, resume, query, kwargs)
        async with _browser(crawl.scrape, asynchronous=True) as browser:
            crawl.scrape["browser"] = browser
            while item := crawl.next_item():
                try:
                    doc = await async_scrape_url(item["url"], **crawl.scrape)
                except Exception as exc:
                    doc = _failure(item["url"], exc)
                yield crawl.finish(item, doc)
                if crawl.delay and crawl.remaining and queue.stats()["pending"]:
                    await asyncio.sleep(crawl.delay)
