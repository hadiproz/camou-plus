"""Bounded, recursive sitemap discovery with local host checks on every hop."""

import gzip
import io
import re
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit

from .url_filter import is_private_or_local_host, valid_url

_MAX_BYTES = 16 * 1024 * 1024
_BARE_AMP = re.compile(r"<!\[CDATA\[.*?\]\]>|&(?!amp;|lt;|gt;|apos;|quot;|#\d+;|#x[\da-fA-F]+;)", re.S)


def _extract_urls_from_xml(xml_text: str) -> tuple[list[str], list[str]]:
    if "<!DOCTYPE" in xml_text.upper():
        return [], []
    xml = _BARE_AMP.sub(lambda m: "&amp;" if m[0] == "&" else m[0], xml_text)
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return [], []
    pages, children = [], []
    for item in root:
        tag = item.tag.split("}")[-1]
        if tag in {"url", "sitemap"}:
            loc = item.findtext("{*}loc", "").strip()
            if loc:
                (children if tag == "sitemap" else pages).append(loc)
    return pages, children


def _allowed(url: str, private: bool) -> bool:
    return valid_url(url) and (private or not is_private_or_local_host(url))


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, private: bool):
        self.private = private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _allowed(newurl, self.private):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


def parse_sitemap(base_url: str, timeout: float = 10.0, limit: int = 5000, max_depth: int = 3,
                  allow_private_hosts: bool = False) -> list[str]:
    if not _allowed(base_url, allow_private_hosts) or limit <= 0:
        return []
    opener = urllib.request.build_opener(_Redirects(allow_private_hosts))
    seen: set[str] = set()
    pages: dict[str, None] = {}

    def collect(url: str, depth: int = 0) -> None:
        if (depth > max_depth or len(pages) >= limit or url in seen
                or not _allowed(url, allow_private_hosts)):
            return
        seen.add(url)
        try:
            with opener.open(url, timeout=timeout) as response:
                raw = response.read(_MAX_BYTES + 1)
            if raw.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                    raw = stream.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                return
            text = raw.decode("utf-8-sig", errors="replace")
        except (OSError, ValueError, EOFError):
            return
        if urlsplit(url).path.endswith("/robots.txt"):
            for link in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", text):
                collect(urljoin(url, link), depth)
            return
        entries, children = _extract_urls_from_xml(text)
        for entry in entries:
            if _allowed(entry, allow_private_hosts):
                pages[entry] = None
                if len(pages) >= limit:
                    return
        for child in children:
            collect(urljoin(url, child), depth + 1)

    if urlsplit(base_url).path.endswith((".xml", ".xml.gz", "/robots.txt")):
        collect(base_url)
    for path in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml", "/robots.txt"):
        if pages:
            break
        collect(urljoin(base_url, path))
    return list(pages)
