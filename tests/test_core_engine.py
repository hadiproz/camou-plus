import base64

import pytest
from fixture_server import FixtureServer

from camou_plus import (
    AsyncCamoucat, SqliteFrontier, async_batch_scrape, async_crawl_site, async_extract_data,
    async_extract_table, async_map_domain, async_scrape_url, batch_scrape, crawl_site,
    extract_data, extract_table, map_domain, scrape_url,
)
from camou_plus.searcher import _results

SCHEMA = {"heading": "h1", "items": {"type": "array", "selector": "li"},
          "target": {"selector": "main a", "attribute": "href"}}
EXPECTED = {"heading": "Fixture Main Heading", "items": ["Item one", "Item two"], "target": "/page-a"}
TABLE = {"headers": ["H1", "H2"], "rows": [["V1", "V2"]]}
ACTIONS = [{"type": "fill", "selector": "#custname", "text": "Alice"},
           {"type": "selectOption", "selector": "#sel", "label": "Bee"},
           {"type": "click", "selector": "#btn"}, {"type": "wait", "selector": "#out"},
           {"type": "scrape"}, {"type": "executeJavascript",
                                "script": "() => ['#custname','#sel'].map(s => document.querySelector(s).value)"}]


@pytest.mark.asyncio
async def test_async_shared_browser(origin, tmp_path):
    async with AsyncCamoucat(headless=True) as browser:
        home = origin + "/"
        opts = {"browser": browser}
        doc = await async_scrape_url(origin + "/contact", formats=["highlights", "summary"], redact_pii=True, **opts)
        assert "[REDACTED_EMAIL]" in doc["highlights"][0] and "[REDACTED_PHONE]" in doc["summary"]
        form = await async_scrape_url(origin + "/form", actions=ACTIONS, **opts)
        assert form["actions"]["javascriptReturns"][0]["value"] == ["Alice", "b"]
        mapped = await async_map_domain(home, sitemap="include", allow_private_hosts=True, **opts)
        assert len(mapped["links"]) == 4
        pages = await async_batch_scrape([origin + "/slow?ms=400", origin + "/page-a"], **opts)
        assert [p["metadata"]["title"] for p in pages] == ["Slow", "Page A"]
        assert (await async_extract_data(home, SCHEMA, **opts))["data"] == EXPECTED
        assert (await async_extract_table(home, **opts))["table"] == TABLE
        crawl_opts = dict(**opts, frontier_db=tmp_path / "async.sqlite", query="orchid", max_depth=1)
        start = origin + "/priority"
        first = [d async for d in async_crawl_site(start, limit=1, **crawl_opts)]
        assert first[0]["metadata"]["depth"] == 0
        rest = [d async for d in async_crawl_site(start, resume=True, **crawl_opts)]
        assert [d["metadata"]["title"] for d in rest] == ["Page B", "Page A"]
        hidden = await async_scrape_url(origin + "/inject", sanitize_for_ai=True, **opts)
        assert "CSS hidden" not in hidden["markdown"] and hidden["metadata"]["security"]["hidden_elements"] == 7
        with FixtureServer() as other:
            doc = await async_scrape_url(f"{origin}/two-origins?port={other.httpd.server_port}",
                                         headers={"X-Fixture": "sent"}, **opts)
            assert doc["metadata"]["title"] == "clean" and doc["markdown"] == "sent"
        assert not browser.contexts


def test_formats_and_metadata(origin, browser):
    formats = ["markdown", "html", "rawHtml", "links", "images", "screenshot@fullPage", "summary",
               {"type": "json", "schema": SCHEMA},
               {"type": "attributes", "selectors": [{"selector": "main a", "attribute": "href"}]}]
    doc = scrape_url(origin + "/", browser=browser, formats=formats, remove_base64_images=True,
                     exclude_tags=[".tracking"], wait_for_selector="main")
    assert doc["json"] == EXPECTED
    assert doc["metadata"]["ogTitle"] == "OG Fixture Title"
    assert doc["metadata"]["favicon"] == origin + "/favicon.ico"
    assert not doc["metadata"]["botBlock"]["blocked"]
    assert "primary paragraph" in doc["summary"] and "# Fixture Main Heading" in doc["markdown"]
    assert "Header noise" not in doc["markdown"] and "Header noise" in doc["html"]
    assert all(word not in doc["rawHtml"] for word in ("data:image", "TRACKME", "ADVERTISEMENT"))
    assert doc["images"] == [origin + "/img/a.png"] and origin + "/page-a" in doc["links"]
    assert doc["attributes"][0]["values"][0] == "/page-a"
    assert base64.b64decode(doc["screenshot"]).startswith(b"\x89PNG")


def test_actions_and_filters(origin, browser):
    doc = scrape_url(origin + "/form", browser=browser, actions=ACTIONS, include_tags=["#out"])
    assert doc["markdown"] == "clicked"
    assert doc["actions"]["scrapes"][0]["markdown"] == "clicked"
    assert doc["actions"]["javascriptReturns"][0]["value"] == ["Alice", "b"]
    language = scrape_url(origin + "/language", browser=browser, headers={"X-Fixture": "sent"},
                          location={"languages": ["de-DE", "en"]})
    assert "de-DE" in language["markdown"] and "sent" in language["markdown"]


def test_redaction_and_query(origin, browser):
    doc = scrape_url(origin + "/contact", browser=browser, redact_pii=True, query="orchid",
                     formats=["markdown", "summary", "highlights"])
    assert doc["metadata"]["piiRedacted"] == {"email": 1, "phone": 1}
    for text in (doc["markdown"], doc["summary"], doc["highlights"][0]):
        assert "[REDACTED_EMAIL]" in text and "[REDACTED_PHONE]" in text and "Unrelated" not in text


def test_cross_origin_script_headers(origin, browser):
    with FixtureServer() as other:
        doc = scrape_url(f"{origin}/two-origins?port={other.httpd.server_port}", browser=browser,
                         headers={"X-Fixture": "sent"})
    assert doc["metadata"]["title"] == "clean" and doc["markdown"] == "sent"


def test_block_metadata(origin, browser):
    meta = scrape_url(origin + "/blocked", browser=browser)["metadata"]
    assert meta["error"] == "HTTP 403" and meta["botBlock"]["provider"] == "cloudflare"


def test_map(origin, browser):
    assert map_domain(origin, sitemap="only")["links"] == []
    links = map_domain(origin, sitemap="only", allow_private_hosts=True, search="page-c",
                       ignore_query_parameters=True)["links"]
    assert links == [origin + "/page-c"]
    mapped = map_domain(origin, browser=browser, allow_private_hosts=True, sitemap="skip", include_metadata=True)
    assert [item["title"] for item in mapped["links"]] == ["NavLink", "Page A"]


def test_batch(origin, browser):
    urls = [origin + "/it's-quoted", "bad", origin + "/page-b"]
    pages = batch_scrape(urls, browser=browser, ignore_invalid_urls=True)
    assert pages.invalid_urls == ["bad"] and not pages[1]["success"]
    assert [p["metadata"]["sourceURL"] for p in pages] == urls
    assert "Quoted Heading" in pages[0]["markdown"]


def test_resume_after_generator_close(origin, browser, tmp_path):
    db = tmp_path / "crawl.sqlite"
    opts = dict(browser=browser, frontier_db=db, max_depth=1, query="orchid")
    start = origin + "/priority"
    stream = crawl_site(start, **opts)
    first = next(stream)
    stream.close()
    assert first["metadata"]["depth"] == 0 and "html" not in first
    with SqliteFrontier(db) as queue:
        assert queue.stats()["acknowledged"] == 1 and queue.stats()["pending"] == 2
    rest = list(crawl_site(start, resume=True, **opts))
    assert [doc["metadata"]["title"] for doc in rest] == ["Page B", "Page A"]
    assert not list(crawl_site(start, resume=True, **opts))


def test_extraction(origin, browser):
    assert extract_data(origin, SCHEMA, browser=browser)["data"] == EXPECTED
    assert extract_table(origin, browser=browser)["table"] == TABLE


def test_search_result_parsing():
    html = '''<div class="result"><a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.org%2Fa">A</a>
              <span class="result__snippet">Snippet</span></div><a class="result__a" href="https://example.org/a">A</a>'''
    assert _results(html, 5) == [{"url": "https://example.org/a", "title": "A", "description": "Snippet"}]
