# camou-plus

**A stealth agentic browser CLI and Python SDK built on [Camoucat](https://github.com/daijro/camoufox) (anti-detect Firefox v159).**

`camou-plus` combines C++-level anti-detect browsing with a zero-DOM-mutation agentic control layer (ARIA snapshots + compact `@eN` refs, stateful session daemon, multi-tab control, compound actions, external PNG annotation, SQLite fingerprint self-healing) and a modernized scraping/crawling SDK (prompt-injection sanitization, BM25 content/frontier ranking, WAF bot-block detection, PII redaction, and Crawlee-style SQLite frontier).

- **Zero-binary repository:** `.venv/`, `.cache/`, and `.config/` stay out of git. `scripts/setup.sh` installs everything reproducibly inside the project folder.
- **Zero-patch isolation:** `env.sh` and `bin/camou` route `XDG_CACHE_HOME` and `XDG_CONFIG_HOME` into `.cache/` and `.config/` inside the checkout, so `camoucore` never writes to `~/.cache` and upgrades never require patching upstream packages.
- **Zero DOM mutation:** snapshots, `@eN` ref resolution, self-healing, and `--annotate` screenshots never inject attributes or overlay nodes into the live page DOM.

---

## Quick Start

Requires Linux with Python 3.11–3.14.

```bash
git clone https://github.com/hadiproz/camou-plus.git
cd camou-plus
scripts/setup.sh
bin/camou doctor --json
```

`scripts/setup.sh` creates an isolated `.venv` using `python3 -m venv` + `pip --no-cache-dir`, installs `camou-plus` and `camoucore[geoip]==0.8.1`, and fetches the stable **Camoucat `v159.0-beta.43`** browser (with bundled uBlock Origin) and pinned `fpgen` model into `.cache/`.

- Set `CAMOU_PYTHON=/path/to/python3.14` to choose a specific interpreter.
- Run `scripts/setup.sh --recreate` to rebuild `.venv/` while reusing the downloaded browser and model cache.
- Optionally link `bin/camou` into your `PATH`:

```bash
ln -sfn "$PWD/bin/camou" ~/.local/bin/camou
```

---

## CLI Usage (`camou`)

`camou` focuses on **stealth interactive browser control** and **single-page stealth capture (`read`)** over a warm background session daemon (`--session <name>`), with automatic idle shutdown (default 600s, configurable via `--idle-timeout` or `CAMOU_SESSION_IDLE_SEC`).

All commands support `--json` for a uniform envelope (`ok`, `command`, `version`, `data`, `errors`, `warnings`). Exit codes: `0` success, `1` runtime error, `2` invalid usage, `3` partial batch or WAF `botBlock` detected.

### Stateful Agentic Browsing

```bash
# Open a URL in a named stealth session
camou --session work open https://example.org

# Inspect the accessibility tree with compact @eN refs (zero DOM mutation)
camou --session work snapshot --interactive

# Act on refs or CSS selectors
camou --session work click @e1
camou --session work fill @e2 "search query"
camou --session work wait --text "Results"

# Execute a compound action batch in a single round-trip
camou --session work act '[
  {"type": "fill", "target": "@e2", "text": "camoucat"},
  {"type": "click", "target": "@e3"},
  {"type": "wait", "text": "Results"},
  {"type": "read", "redact_pii": true}
]' --json

# Multi-tab control inside the same warm browser
camou --session work tabs new https://example.com
camou --session work tabs list
camou --session work tabs switch 0
camou --session work tabs close 1

# External PNG screenshots (bounding boxes drawn via Pillow, zero DOM mutation)
camou --session work shot --annotate -o /tmp/camou/runs/annotated.png
camou --session work shot --ref @e1 -o /tmp/camou/runs/element.png

# Inspect captured network requests, classified endpoints, and console errors
camou --session work recon --limit 50

# Persist cookies & storage state, then close cleanly
camou --session work state save /tmp/camou/state.json
camou --session work close
```

### One-Shot Stealth Page Capture

```bash
# Read a single WAF-protected page to sanitized Markdown (no lingering daemon)
camou read https://example.org --sanitize mark --redact-pii --query "pricing"
camou read https://example.org --json
```

In human output mode, outputs over 10,000 characters are automatically spilled to `/tmp/camou/runs/` (override with `CAMOU_RUN_DIR`) with a preview and file path printed to stdout. Pass `--full` for unclipped output.

For a compact agent-oriented reference, see [SKILL.md](SKILL.md).

---

## Python SDK (`camou_plus`)

Source `env.sh` (or run with `.venv/bin/python` with `XDG_CACHE_HOME`/`XDG_CONFIG_HOME` set) when using the Python SDK directly:

```bash
source env.sh
```

### High-Level Scraping, Extraction & Crawling

```python
from camou_plus import (
    Camoucat,
    scrape_url,
    map_domain,
    batch_scrape,
    crawl_site,
    extract_data,
    extract_table,
    search_and_scrape,
)

# Reuse one Camoucat browser across calls
with Camoucat(headless=True) as browser:
    page = scrape_url(
        "https://example.org",
        browser=browser,
        formats=["markdown", "highlights", "links"],
        sanitize_for_ai="mark",  # "mark" (default) | "strip" | "off"
        redact_pii=True,
        query="domain",
    )
    print(page["metadata"]["botBlock"])
    print(page["markdown"])

# Persistent resumable crawl with SQLite frontier (Crawlee v4 state machine + BM25 priority)
for doc in crawl_site(
    "https://example.org",
    max_depth=2,
    limit=20,
    frontier_db="/tmp/camou/frontier.sqlite3",
    resume=True,
    query="documentation",
):
    print(doc["metadata"]["url"], len(doc["markdown"]))
```

### Stateful Agentic Session & Self-Healing

```python
from camou_plus import CamouSession

with CamouSession(headless=True) as session:
    session.goto("https://example.org")
    snap = session.snapshot(interactive_only=True)
    print(snap.tree)
    session.click("@e1")
    shot = session.shot(annotate=True)
    doc = session.read(sanitize_for_ai="mark")
```

### Key Features

- **Prompt-Injection Sanitization (`sanitize_for_ai`):** Detects hidden text (`display:none`, `visibility:hidden`, `opacity:0`, `font-size:0`, `hidden`, `aria-hidden="true"`, offscreen parking) via in-page `getComputedStyle` with a Python fallback. Defaults to `"mark"` (wraps hidden regions in untrusted-data markers and attaches `metadata["security"]`) so legitimate hidden UI (accordions, tabs) is not silently lost; supports `"strip"` and `"off"`.
- **WAF Bot-Block Detection (`detect_bot_block`):** Structured detection for Cloudflare/Turnstile, DataDome, Akamai, PerimeterX/HUMAN, Kasada, AWS WAF, and 403/429 challenge pages, attached to `metadata["botBlock"]` and surfaced via CLI exit code `3`.
- **SQLite Fingerprint Self-Healing (`HealingStore`):** Persists structural element fingerprints in WAL-mode SQLite with automatic TTL pruning + `VACUUM` and read-only candidate scoring when CSS selectors break.
- **SQLite Crawl Frontier (`SqliteFrontier`):** Resumable `pending -> leased -> committed -> acknowledged` queue with BM25 URL prioritization and automatic TTL pruning + `VACUUM`.

---

## Testing

```bash
source env.sh
pytest -v
```

The test suite runs against a local `FixtureServer` and verifies zero-patch isolation, prompt-injection sanitization, PII redaction, SSRF/sitemap hardening, bot-block detection, SQLite frontier state machine + TTL/vacuum, zero DOM mutation (`MutationObserver`), SQLite self-healing, external PNG annotation, session daemon lifecycle, and end-to-end CLI workflows.

---

## Acknowledgements & Inspirations

`camou-plus` builds on and draws inspiration from the following open-source projects:

- [**Camoucat (formerly Camoufox)**](https://github.com/daijro/camoufox) & [**CamouCore**](https://github.com/CamouBrowser/camoucore) — Anti-detect Firefox browser, `fpgen` coherent fingerprinting, isolated-world evaluation, and launcher core.
- [**agent-browser**](https://github.com/vercel-labs/agent-browser) — Stateful session daemon, compact `@eN` accessibility refs, `--annotate`, and storage state UX.
- [**browser-use**](https://github.com/browser-use/browser-use) — Zero-DOM-mutation philosophy and compact accessibility snapshots.
- [**browse**](https://github.com/anomalyco/browse) — Multi-tab session control, rich `wait` conditions (`--text`/`--text-gone`/`--url`), compound batch actions (`act`), element screenshots, and console capture.
- [**Scrapling**](https://github.com/D4Vinci/Scrapling) — Persistent SQLite element fingerprint self-healing, prompt-injection sanitization signals, and SSRF/sitemap hardening.
- [**Crawl4AI**](https://github.com/unclecode/crawl4ai) — BM25 content filtering and BM25 crawl frontier prioritization.
- [**Katana**](https://github.com/projectdiscovery/katana) — Bot-protection block detection and endpoint URL hygiene/classification.
- [**Crawlee**](https://github.com/apify/crawlee) — Persistent request queue state machine (`pending -> leased -> committed -> acknowledged`).
- [**Firecrawl**](https://github.com/firecrawl/firecrawl) & [**obx-scraper**](https://github.com/hadiproz/obx-scraper) — High-level scraping/extraction API design, `highlights` & `redact_pii`, uniform `--json` CLI envelopes, exit codes `0/1/2/3`, and ephemeral `/tmp` run spills.

## License

MIT License — see [LICENSE](LICENSE).
