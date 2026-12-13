"""Report challenge pages so callers can distinguish them from page content."""

import re
from typing import Any

_CHALLENGES = {
    "cloudflare": r"cf-browser-verification|/cdn-cgi/challenge-platform|cf-turnstile|challenges\.cloudflare\.com/turnstile|cf-mitigated: challenge|<title>\s*just a moment",
    "datadome": r"(?:geo\.)?captcha-delivery\.com|x-datadome|datadome\.co/|datadome[=.]",
    "akamai": r"\b_abck\b|access denied[\s\S]{0,1000}reference\s*#",
    "perimeterx": r"px-captcha|\b_px\w*\s*=|captcha\.px-cloud\.net|perimeterx\.net",
    "kasada": r"x-kpsdk-|kpsdk\.|kasada\.io|/ips\.js",
    "aws_waf": r"awswaf|aws-waf|challenge\.js",
}


def detect_bot_block(status_code: int | None, html: str, title: str = "", url: str = "",
                     headers: dict | None = None) -> dict[str, Any]:
    denied = status_code in {403, 429}
    signals = [f"HTTP {status_code}"] if denied else []
    header_text = "\n".join(f"{k}: {v}" for k, v in (headers or {}).items())
    text = f"<title>{title}</title>\n{html}\n{url}\n{header_text}".lower()
    provider = None
    for name, pattern in _CHALLENGES.items():
        if re.search(pattern, text) or (denied and name in text):
            provider = name
            signals.append(f"{name} challenge")
            break
    if denied and not provider:
        provider = "generic"
    confidence = (0.99 if denied else 0.9) if provider and provider != "generic" else (0.65 if denied else 0.0)
    return {"blocked": bool(signals), "provider": provider, "signals": signals, "confidence": confidence}
