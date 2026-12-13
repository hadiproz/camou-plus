import re
import sqlite3

import pytest

from camou_plus import SqliteFrontier, detect_bot_block, extract_highlights, redact_pii
from camou_plus.utils.content_filter import filter_content_by_bm25, score_url_bm25
from camou_plus.utils.endpoint_extractor import classify_endpoint
from camou_plus.utils.html_to_markdown import convert_html_to_markdown
from camou_plus.utils.options import headers_from_location, normalize_formats, validate_actions, with_retries
from camou_plus.utils.sitemap_parser import parse_sitemap
from camou_plus.utils.url_filter import is_private_or_local_host, match_url_pattern, normalize_url


@pytest.mark.parametrize(("status", "body", "name"), [
    (503, "<title>Just a moment...</title>", "cloudflare"),
    (200, '<div class="cf-turnstile">', "cloudflare"),
    (403, "geo.captcha-delivery.com", "datadome"),
    (403, "Access Denied Reference #123", "akamai"),
    (403, "px-captcha", "perimeterx"),
    (403, "x-kpsdk-ct", "kasada"),
    (202, "awswaf challenge.js", "aws_waf"),
    (403, "Forbidden", "generic"), (429, "Too many requests", "generic"),
])
def test_block_signals(status, body, name):
    result = detect_bot_block(status, body)
    assert result["blocked"] and result["provider"] == name
    assert result["signals"] and 0.5 <= result["confidence"] <= 1


def test_provider_in_prose():
    doc = detect_bot_block(200, "<p>Cloudflare is a CDN.</p>", headers={"Server": "cloudflare"})
    assert doc == {"blocked": False, "provider": None, "signals": [], "confidence": 0.0}


def test_pii():
    text = ("alice@example.org +1 (212) 555-0198 123-45-6789, 4111 1111 1111 1111, "
            "Bearer example.token-123 and sk-example12345 and API_KEY=examplevalue")
    clean, counts = redact_pii(text)
    assert counts == {"email": 1, "phone": 1, "ssn": 1, "credit_card": 1, "api_key": 3}
    for name, count in counts.items():
        assert clean.count(f"[REDACTED_{name.upper()}]") == count
    assert "example" not in clean and redact_pii(clean) == (clean, {})


def test_highlights():
    text = "# Intro\n\n" + "Ordinary prose. " * 4 + "Rare orchid.\n\nRare orchid."
    assert extract_highlights(text, "orchid", 1) == ["Rare orchid."]
    assert extract_highlights(text, max_highlights=0) == []
    assert len(extract_highlights("a" * 300)[0]) <= 240


def test_gfm():
    html = """<nav>noise</nav><main><h2>Title</h2><p><a href='/link'>Link</a> and <b>bold</b></p>
        <pre><code>a &lt; b</code></pre><table><tr><th>H</th></tr><tr><td>A|B</td></tr></table></main>"""
    md = convert_html_to_markdown(html, base_url="https://example.org")
    assert "noise" not in md and "## Title" in md and "[Link](https://example.org/link) and **bold**" in md
    assert "```\na < b\n```" in md and "| H |\n| --- |\n| A\\|B |" in md


@pytest.mark.parametrize("host", ["localhost", "localhost.", "127.1", "127.0.0.1", "10.1.2.3", "172.31.2.3",
                                  "192.168.1.2", "169.254.169.254", "[::1]", "[fc00::1]", "[fe80::1]",
                                  "[::ffff:127.0.0.1]", "metadata.google.internal"])
def test_local_literals(host):
    assert is_private_or_local_host(f"http://{host}/")


def test_urls():
    assert not is_private_or_local_host("https://example.org")
    assert not is_private_or_local_host("https://8.8.8.8")
    assert normalize_url("https://WWW.Example.org/a/?z=1&utm_source=y&a=2#part") == "https://example.org/a?a=2&z=1"
    opts = dict(root_domain="https://example.org", include_subdomains=True)
    assert not match_url_pattern("https://notexample.org", **opts)
    assert match_url_pattern("https://sub.example.org/a", allow_patterns=[re.compile("/a$")], **opts)


def test_sitemap(origin):
    assert parse_sitemap(origin) == []
    assert parse_sitemap(origin, allow_private_hosts=True, max_depth=0) == []
    assert parse_sitemap(origin, allow_private_hosts=True) == [
        origin + "/page-a", origin + "/page-b", origin + "/page-c?utm_source=x&id=7&lang=en"]
    assert parse_sitemap(origin + "/robots.txt", allow_private_hosts=True, limit=1) == [origin + "/page-a"]


def test_classify_supplied_urls():
    inputs = [r"\/api\/v1", "/graphql?op=demo", "wss://example.org/events", "/image.png?v=2", "/help"]
    assert list(map(classify_endpoint, inputs)) == ["rest", "graphql", "websocket", "asset", "other"]


def test_bm25():
    md = "# Title\n\nOrchid guide\n\nUnrelated details"
    assert filter_content_by_bm25(md, "orchid") == "# Title\n\nOrchid guide"
    assert filter_content_by_bm25(md, "lily") == md
    assert filter_content_by_bm25("Orchid guide", "lily", allow_empty=True) == ""
    assert filter_content_by_bm25("Orchid guide", "lily", {"allowEmpty": True}) == ""
    assert score_url_bm25("/other", "Orchid guide", "orchid") > score_url_bm25("/other", "Guide", "orchid")
    assert score_url_bm25("/orchid-guide", "", "orchid") > 0


def test_validation_and_retry():
    assert normalize_formats(["screenshot@fullPage", "screenshot"])["screenshot"]["fullPage"]
    for bad in ("pdf", "bogus", "attributes"):
        with pytest.raises(ValueError):
            normalize_formats([bad])
    with pytest.raises(ValueError):
        validate_actions([{"type": "wait", "selector": "body", "ms": 20}])
    assert headers_from_location({"languages": ["fr", "en"]}) == {"Accept-Language": "fr, en;q=0.9"}
    attempts = iter([False, True])

    def transient():
        if not next(attempts):
            raise TimeoutError
        return "ok"

    assert with_retries(transient, retries=1, delay=0) == "ok"


def test_priority_and_transitions(tmp_path):
    path = tmp_path / "work.sqlite"
    with SqliteFrontier(path) as q:
        assert q.enqueue("a", depth=1) and not q.enqueue("a")
        q.enqueue("b", depth=2, priority=1)
        q.enqueue("c", depth=1, priority=1)
        q.enqueue("d", depth=1, priority=1)
        with pytest.raises(ValueError):
            q.ack("a")
        assert q.lease_next()["url"] == "c"
        assert q.stats()["leased"] == 1
        q.commit("c")
        assert q.stats()["committed"] == 1
        q.ack("c")
        assert q.lease_next()["url"] == "d"
        q.fail("d", "offline")
        assert q.lease_next()["url"] == "b"
    with SqliteFrontier(path) as q:
        q.restart(resume=True)
        assert q.lease_next()["url"] == "b"
        assert q.lease_next()["url"] == "a"
        assert q.lease_next() is None
        assert q.stats() == dict(pending=0, leased=2, committed=0, acknowledged=1, failed=1)


def test_ttl_and_vacuum(tmp_path, monkeypatch):
    path = tmp_path / "aged.sqlite"
    monkeypatch.setattr("camou_plus.frontier.time.time", lambda: 100.0)
    with SqliteFrontier(path) as q:
        q.enqueue("stale" + "x" * 65536)
        monkeypatch.setattr("camou_plus.frontier.time.time", lambda: 200.0)
        q.enqueue("fresh")
    with SqliteFrontier(path, ttl_seconds=50) as q:
        assert q.stats()["pending"] == 1 and q.lease_next()["url"] == "fresh"
        assert q.prune_expired(0) == 1
        assert q.prune_expired(0) == 0
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA freelist_count").fetchone()[0] == 0
    finally:
        db.close()
