"""Build SDK results from an immutable browser snapshot."""

from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from .utils.bot_block import detect_bot_block
from .utils.content_filter import filter_content_by_bm25
from .utils.html_to_markdown import content_root, extract_highlights, redact_pii, render_markdown
from .utils.options import summarize_markdown
from .utils.sanitize import computed_hidden, prefix_security_notice, sanitize_tree, security_metadata
from .utils.url_filter import valid_url

Document = dict[str, Any]
_META = {
    "description": "description", "keywords": "keywords", "robots": "robots", "og:title": "ogTitle",
    "og:description": "ogDescription", "og:url": "ogUrl", "og:image": "ogImage",
    "og:site_name": "ogSiteName", "article:section": "articleSection", "article:tag": "articleTag",
    "article:published_time": "publishedTime", "article:modified_time": "modifiedTime",
}
_ADS = ("[id*='google_ads'],[class*='adsbygoogle'],[id^='div-gpt-ad'],"
        "[class*='ad-banner'],[aria-label='advertisement']")


def _metadata(soup: BeautifulSoup, requested: str, url: str, status: int,
              headers: dict[str, str], raw: str) -> Document:
    title = soup.title.get_text(strip=True) if soup.title else ""
    canonical = soup.select_one('link[rel="canonical"]')
    meta: Document = {
        "title": title, "url": url, "sourceURL": requested, "statusCode": status,
        "contentType": headers.get("content-type"), "proxyUsed": "camoucat",
        "canonical": canonical.get("href") if canonical else url,
        "botBlock": detect_bot_block(status, raw, title, url, headers),
    }
    if soup.html and soup.html.get("lang"):
        meta["language"] = soup.html["lang"]
    if icon := soup.select_one('link[rel~="icon"][href]'):
        meta["favicon"] = urljoin(url, str(icon["href"]))
    for tag in soup.select("meta[content]"):
        key = _META.get(str(tag.get("name") or tag.get("property")))
        if key:
            meta.setdefault(key, tag["content"])
    if "ogDescription" in meta:
        meta.setdefault("description", meta["ogDescription"])
    if status >= 400:
        meta["error"] = f"HTTP {status}"
    return meta


def _prune(soup: BeautifulSoup, opts: Document) -> None:
    if selectors := opts.get("include_tags"):
        matches = soup.select(",".join(selectors))
        if matches and soup.body:
            keep = {id(el) for match in matches for el in (match, *match.parents, *match.descendants)}
            for node in list(soup.body.descendants):
                if node.parent and id(node) not in keep:
                    node.extract()
    exclude = list(opts.get("exclude_tags") or [])
    if opts.get("block_ads", True):
        exclude.append(_ADS)
    if exclude:
        for el in soup.select(",".join(exclude)):
            el.decompose()
    if opts.get("remove_base64_images"):
        for img in soup.select('img[src^="data:image/" i]'):
            img["src"] = ""


def _schema(root: Tag, schema: Document) -> Document:
    result = {}
    for name, spec in schema.items():
        if isinstance(spec, str):
            spec = {"selector": spec}
        many = spec.get("type") == "array"
        selector = spec.get("selector", "li" if many else None)
        nodes = root.select(selector) if selector else [root]
        values = []
        for node in nodes if many else nodes[:1]:
            if "fields" in spec:
                values.append(_schema(node, spec["fields"]))
            elif "attribute" in spec:
                values.append(node.get(spec["attribute"]))
            else:
                values.append(node.get_text().strip())
        result[name] = values if many else next(iter(values), None)
    return result


def anchors(soup: Tag, base: str) -> dict[str, str]:
    links = {}
    for a in soup.select("a[href]"):
        try:
            href = urljoin(base, str(a["href"]))
        except ValueError:
            continue
        if valid_url(href):
            links.setdefault(href, a.get_text(" ", strip=True)[:200])
    return links


def build_document(snapshot: Document, requested: str, url: str, status: int,
                   headers: dict[str, str], opts: Document) -> Document:
    raw = snapshot["html"]
    base = snapshot.get("base") or url
    soup = BeautifulSoup(raw, "lxml")
    meta = _metadata(soup, requested, url, status, headers, raw)
    result: Document = {"success": True, "metadata": meta}
    fmt = opts["format_map"]
    hidden = computed_hidden(soup, snapshot.get("hidden", []))
    _prune(soup, opts)
    for key in {"html", "rawHtml"} & fmt.keys():
        result[key] = str(soup)
    if "links" in fmt or opts.get("_anchors"):
        links = anchors(soup, base)
        if "links" in fmt:
            result["links"] = list(links)
        if opts.get("_anchors"):
            result["_anchors"] = links
    if "images" in fmt:
        images = (urljoin(base, str(img["src"])) for img in soup.select("img[src]") if img["src"])
        result["images"] = list(dict.fromkeys(src for src in images if valid_url(src)))
    if "attributes" in fmt:
        result["attributes"] = []
        for spec in fmt["attributes"]["selectors"]:
            attr = spec["attribute"]
            values = [el[attr] for el in soup.select(spec["selector"]) if el.has_attr(attr)]
            result["attributes"].append({**spec, "values": values})
    if "json" in fmt:
        schema = fmt["json"].get("schema") or opts.get("json_schema") or {}
        result["json"] = _schema(soup.body or soup, schema)
    if {"markdown", "summary", "highlights"} & fmt.keys():
        report = sanitize_tree(soup, opts["mode"], hidden)
        root = content_root(soup, opts.get("only_main_content", True))
        markdown = render_markdown(root, base)
        query = opts.get("query")
        if query:
            markdown = filter_content_by_bm25(markdown, query)
        if opts.get("redact_pii"):
            markdown, meta["piiRedacted"] = redact_pii(markdown)
            report.pop("samples", None)
        if security := security_metadata(report):
            meta["security"] = security
        if "markdown" in fmt:
            result["markdown"] = prefix_security_notice(markdown, report)
        if "summary" in fmt:
            result["summary"] = summarize_markdown(markdown, fmt["summary"].get("maxChars", 800))
        if "highlights" in fmt:
            config = fmt["highlights"]
            result["highlights"] = extract_highlights(markdown, config.get("query", query),
                                                      config.get("maxHighlights", 5))
    return result
