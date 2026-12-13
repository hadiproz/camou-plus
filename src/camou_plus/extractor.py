"""CSS schema and table extraction using the standard capture pipeline."""

from typing import Any

from bs4 import BeautifulSoup

from ._document import Document
from .scraper import async_scrape_url, scrape_url


def _options(schema: Document, kwargs: Document) -> Document:
    if not isinstance(schema, dict) or not schema:
        raise ValueError("schema mapping object is required")
    return {**kwargs, "formats": [{"type": "json", "schema": schema}]}


def extract_data(url: str, schema: Document, **kwargs: Any) -> Document:
    doc = scrape_url(url, **_options(schema, kwargs))
    return {"success": True, "url": url, "data": doc["json"]}


async def async_extract_data(url: str, schema: Document, **kwargs: Any) -> Document:
    doc = await async_scrape_url(url, **_options(schema, kwargs))
    return {"success": True, "url": url, "data": doc["json"]}


def _table(html: str, selector: str) -> Document:
    table = BeautifulSoup(html, "lxml").select_one(selector)
    if not table:
        return {"success": False, "table": None}
    headers = [th.get_text(strip=True) for th in table.select("th")]
    rows = [[cell.get_text(strip=True) for cell in row.select("td")] for row in table.select("tr:has(td)")]
    return {"success": True, "table": {"headers": headers, "rows": rows}}


def extract_table(url: str, table_selector: str = "table", **kwargs: Any) -> Document:
    doc = scrape_url(url, **{**kwargs, "formats": ["html"]})
    return _table(doc["html"], table_selector)


async def async_extract_table(url: str, table_selector: str = "table", **kwargs: Any) -> Document:
    doc = await async_scrape_url(url, **{**kwargs, "formats": ["html"]})
    return _table(doc["html"], table_selector)
