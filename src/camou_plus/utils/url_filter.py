"""HTTP URL validation, canonical deduplication keys and local-address checks."""

import ipaddress
import re
import socket
from collections.abc import Sequence
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

Patterns = Sequence[str | re.Pattern[str]]
_TRACKING = re.compile(r"^(utm_|(?:ref|referrer|fbclid|gclid|msclkid|mc_cid|mc_eid|_ga|igshid)$)", re.I)


def valid_url(url: str) -> bool:
    try:
        if not isinstance(url, str) or "\\" in url:
            return False
        parts = urlsplit(url)
        return (parts.scheme in {"http", "https"} and bool(parts.hostname)
                and not re.search(r"\s", parts.netloc) and parts.port != 0)
    except ValueError:
        return False


def is_private_or_local_host(url: str) -> bool:
    """Reject local literals and names without DNS. This cannot detect DNS rebinding."""
    if not valid_url(url):
        return True
    host = unquote(urlsplit(url).hostname or "").lower().rstrip(".")
    if not host or host in {"localhost", "localhost6", "ip6-localhost", "metadata", "metadata.google.internal"}:
        return True
    if host.endswith((".localhost", ".local", ".internal")) or any(c in host for c in "/\\@\x00"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # inet_aton handles abbreviated and integer IPv4 spellings without DNS.
        try:
            address = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError, UnicodeError):
            return ":" in host or "." not in host
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not address.is_global or address.is_multicast


def _matches(url: str, pattern: str | re.Pattern[str]) -> bool:
    if isinstance(pattern, re.Pattern):
        return bool(pattern.search(url))
    return pattern in url or bool(re.fullmatch(re.escape(pattern).replace(r"\*", ".*"), url, re.I))


def match_url_pattern(url: str, search: str | None = None, allow_patterns: Patterns | None = None,
                      ignore_patterns: Patterns | None = None, include_subdomains: bool = False,
                      max_depth: int | None = None, root_domain: str | None = None) -> bool:
    if not valid_url(url):
        return False
    parts = urlsplit(url)
    if root_domain:
        host = parts.hostname or ""
        root = urlsplit(root_domain if "://" in root_domain else "//" + root_domain).hostname
        if not root or (host != root and not (include_subdomains and host.endswith("." + root))):
            return False
    if max_depth is not None and len(list(filter(None, parts.path.split("/")))) > max_depth:
        return False
    if search and search.casefold() not in url.casefold():
        return False
    return (not any(_matches(url, p) for p in ignore_patterns or ())
            and (not allow_patterns or any(_matches(url, p) for p in allow_patterns)))


def normalize_url(url: str, ignore_query_parameters: bool = False) -> str:
    if not valid_url(url):
        return url
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    if ":" in host:
        host = f"[{host}]"
    if parts.port:
        host += f":{parts.port}"
    params = [] if ignore_query_parameters else parse_qsl(parts.query, keep_blank_values=True)
    query = urlencode(sorted((k, v) for k, v in params if not _TRACKING.match(k)))
    return urlunsplit((parts.scheme, host, parts.path.rstrip("/") or "/", query, ""))
