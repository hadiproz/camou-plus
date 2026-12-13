"""BM25 ranking for paragraphs and crawl candidates."""

import math
import re
from collections import Counter
from typing import Any
from urllib.parse import unquote_plus


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def bm25_scores(documents: list[str], query: str, k1: float = 1.5, b: float = 0.75,
                *, average_length: float | None = None) -> list[float]:
    corpus = [Counter(_tokens(text)) for text in documents]
    n = len(corpus)
    avg = average_length or sum(doc.total() for doc in corpus) / max(1, n) or 1
    df = Counter(term for doc in corpus for term in doc)
    weights = {term: math.log((n + 1) / (df[term] + 0.5)) for term in set(_tokens(query))}
    scores = []
    for doc in corpus:
        norm = k1 * (1 - b + b * doc.total() / avg)
        scores.append(sum(weights[t] * doc[t] * (k1 + 1) / (doc[t] + norm)
                          for t in weights if doc[t]))
    return scores


def score_url_bm25(url: str, anchor_text: str, query: str) -> float:
    # Use a common length baseline so independently discovered links are comparable.
    return bm25_scores([f"{unquote_plus(url)} {anchor_text}"], query, average_length=12)[0]


def filter_content_by_bm25(markdown: str | None, query: str | None,
                           options: dict[str, Any] | None = None, *, allow_empty: bool = False) -> str:
    if not markdown or not query or not _tokens(query):
        return markdown or ""
    opts = options or {}
    paragraphs = [p.strip() for p in markdown.split("\n\n") if p.strip()]
    scores = bm25_scores(paragraphs, query, opts.get("k1", 1.5), opts.get("b", 0.75))
    headers = {i for i, p in enumerate(paragraphs)
               if opts.get("keepHeaders", True) and re.match(r"^#{1,6}\s", p)}
    matches = [i for i, score in enumerate(scores)
               if i not in headers and score >= opts.get("threshold", 0.1)]
    if not matches and not (allow_empty or opts.get("allowEmpty")):
        return markdown
    limit = opts.get("maxParagraphs")
    if limit and limit > 0:
        matches = sorted(matches, key=scores.__getitem__, reverse=True)[:limit]
    return "\n\n".join(paragraphs[i] for i in sorted(headers.union(matches)))
