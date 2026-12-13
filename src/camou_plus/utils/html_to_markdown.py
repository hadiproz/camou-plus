"""Offline HTML to GitHub-flavored Markdown, text redaction and ranking."""

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .content_filter import bm25_scores
from .sanitize import HIDDEN_END, HIDDEN_START, prefix_security_notice, sanitize_html


def content_root(soup: BeautifulSoup, main: bool) -> Tag:
    for node in soup.find_all(string=lambda s: isinstance(s, Comment)):
        node.extract()
    noise = "script,style,noscript,svg,template" + (",nav,footer,header,aside" if main else "")
    for node in soup.select(noise):
        node.decompose()
    if main:
        return soup.select_one("main,article,#content,.content,.post") or soup.body or soup
    return soup.body or soup


def remove_noise_tags(html_str: str) -> str:
    return content_root(BeautifulSoup(html_str, "lxml"), False).decode_contents()


def extract_main_content_html(html_str: str) -> str:
    return content_root(BeautifulSoup(html_str, "lxml"), True).decode_contents()


def _table(table: Tag) -> str:
    rows = []
    for row in table.select("tr"):
        cells = [c.get_text(" ", strip=True).replace("|", r"\|") for c in row.select("th,td")]
        if cells:
            rows.append("| " + " | ".join(cells) + " |")
            if len(rows) == 1:
                rows.append("| " + " | ".join(["---"] * len(cells)) + " |")
    return "\n".join(rows)


def render_markdown(root: Tag, base_url: str) -> str:
    def render(node: Tag | NavigableString) -> str:
        if isinstance(node, NavigableString):
            return re.sub(r"\s+", " ", str(node))
        tag = node.name
        if tag == "pre":
            return f"\n\n```\n{node.get_text().strip()}\n```\n\n"
        if tag == "table":
            return f"\n\n{_table(node)}\n\n"
        if tag == "br":
            return "\n"
        if tag == "hr":
            return "\n\n---\n\n"
        if tag == "img":
            src = str(node.get("src", ""))
            return f"![{node.get('alt', '')}]({urljoin(base_url, src) if src else ''})"
        inner = "".join(render(child) for child in node.children)
        text = inner.strip()
        if not text:
            return inner
        if tag == "a" and node.has_attr("href"):
            return f"[{text}]({urljoin(base_url, str(node['href']))})"
        if tag in {"strong", "b", "em", "i", "code", "del", "s"}:
            marker = {"strong": "**", "b": "**", "em": "*", "i": "*", "code": "`"}.get(tag, "~~")
            return marker + text + marker
        if tag == "li":
            bullet = "1." if node.parent.name == "ol" else "-"
            return f"\n{bullet} {text}"
        if tag == "blockquote":
            text = "> " + text.replace("\n", "\n> ")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            text = "#" * int(tag[1]) + " " + text
        elif tag not in {"p", "div", "section", "article", "ul", "ol", "main", "header", "footer", "nav"}:
            return inner
        return f"\n\n{text}\n\n"

    return re.sub(r"\n(?:[ \t]*\n)+", "\n\n", render(root)).strip()


def convert_html_to_markdown(html_content: str, only_main_content: bool = True,
                             base_url: str = "", sanitize_mode: str | bool = "mark") -> str:
    if not html_content:
        return ""
    html, report = sanitize_html(html_content, sanitize_mode)
    root = content_root(BeautifulSoup(html, "lxml"), only_main_content)
    return prefix_security_notice(render_markdown(root, base_url), report)


_PII = {
    "email": re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}\b"),
    "api_key": re.compile(r"(?i)\b(?:bearer\s+[\w.~+/-]+=*|(?:x-)?api[_ -]?key[\"']?\s*[:=]\s*[\"']?[\w.~+/-]+=*|(?:sk[-_]|pk_live_|ghp_|AKIA|AIza)[\w-]{8,})"),
    "ssn": re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"),
    "credit_card": re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"),
    "phone": re.compile(r"(?<!\w)(?:\+?\d{1,3}[ .-]?)?(?:\(\d{2,4}\)|\d{2,4})[ .-]?\d{3,4}[ .-]?\d{4}(?!\w)"),
}


def redact_pii(text: str) -> tuple[str, dict[str, int]]:
    counts = {}
    for name, pattern in _PII.items():
        text, count = pattern.subn(f"[REDACTED_{name.upper()}]", text)
        if count:
            counts[name] = count
    return text, counts


def extract_highlights(markdown: str, query: str | None = None, max_highlights: int = 5) -> list[str]:
    if max_highlights <= 0:
        return []
    candidates: dict[str, None] = {}
    for line in markdown.splitlines():
        line = line.strip()
        if not line or line.startswith(("> SECURITY NOTICE", "```", "| ---")):
            continue
        for snippet in re.split(r"(?<=[.!?])\s+", line):
            if snippet not in {HIDDEN_START, HIDDEN_END}:
                candidates[snippet] = None
    items = list(candidates)
    scores = bm25_scores(items, query or "")
    order = sorted(range(len(items)), key=lambda i: (scores[i], min(len(items[i]), 120)), reverse=True)
    return [items[i] if len(items[i]) <= 240 else items[i][:239] + "…" for i in order[:max_highlights]]
