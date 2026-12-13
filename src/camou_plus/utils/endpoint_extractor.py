"""Classify a caller-supplied URL without executing scripts or making requests."""

import re
from urllib.parse import urlsplit


def classify_endpoint(url: str) -> str:
    parts = urlsplit(url.replace(r"\/", "/"))
    path = parts.path.lower()
    if parts.scheme in {"ws", "wss"}:
        return "websocket"
    if re.search(r"/graphql(?:/|$)", path):
        return "graphql"
    if re.search(r"\.(?:m?js|css|map|woff2?|ttf|jpe?g|png|gif|svg|ico|webp|avif|mp4|pdf)$", path):
        return "asset"
    if re.search(r"/(?:api|rest|v\d+|services)(?:/|$)", path):
        return "rest"
    return "other"
