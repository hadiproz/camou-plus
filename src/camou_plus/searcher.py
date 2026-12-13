"""Search DuckDuckGo's HTML results and optionally capture each result in order."""

from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from ._document import Document
from .crawler import async_batch_scrape, batch_scrape
from .scraper import _browser, async_scrape_url, scrape_url
from .utils.url_filter import is_private_or_local_host, valid_url

_SEARCH = "https://html.duckduckgo.com/html/"


def _search_url(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query is required")
    return _SEARCH + "?" + urlencode({"q": query})


def _results(html: str, limit: int) -> list[Document]:
    soup = BeautifulSoup(html, "lxml")
    links: dict[str, Document] = {}
    for anchor in soup.select(".result__a, a[data-testid='result-title-a']"):
        if len(links) >= limit:
            break
        href = urljoin(_SEARCH, str(anchor.get("href", "")))
        url = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
        if not valid_url(url) or is_private_or_local_host(url):
            continue
        host = urlsplit(url).hostname or ""
        if host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
            continue
        row = anchor.find_parent(class_="result") or anchor.find_parent(attrs={"data-testid": "result"})
        snippet = row.select_one(".result__snippet,[data-result='snippet']") if row else None
        links.setdefault(url, {"url": url, "title": anchor.get_text(strip=True),
                               "description": snippet.get_text(" ", strip=True) if snippet else ""})
    return list(links.values())


def _merge(query: str, links: list[Document], pages: list[Document]) -> Document:
    for link, doc in zip(links, pages):
        link.update(markdown=doc.get("markdown", ""), metadata=doc["metadata"])
        if not doc["success"]:
            link["error"] = doc["error"]
    return {"success": True, "query": query, "results": links}


def search_and_scrape(query: str, limit: int = 5, scrape_results: bool = True, **kwargs: Any) -> Document:
    url = _search_url(query)
    with _browser(kwargs) as browser:
        try:
            doc = scrape_url(url, browser=browser, formats=["html"], timeout=kwargs.get("timeout", 15000))
            links = _results(doc["html"], limit)
        except Exception as exc:
            return {"success": False, "error": str(exc), "query": query, "results": []}
        kwargs["browser"] = browser
        pages = batch_scrape([link["url"] for link in links], **kwargs) if scrape_results else []
        return _merge(query, links, pages)


async def async_search_and_scrape(query: str, limit: int = 5, scrape_results: bool = True,
                                  **kwargs: Any) -> Document:
    url = _search_url(query)
    async with _browser(kwargs, asynchronous=True) as browser:
        try:
            doc = await async_scrape_url(url, browser=browser, formats=["html"], timeout=kwargs.get("timeout", 15000))
            links = _results(doc["html"], limit)
        except Exception as exc:
            return {"success": False, "error": str(exc), "query": query, "results": []}
        kwargs["browser"] = browser
        pages = await async_batch_scrape([link["url"] for link in links], **kwargs) if scrape_results else []
        return _merge(query, links, pages)
