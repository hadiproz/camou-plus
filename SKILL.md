# camou CLI — Agent Skill & Quick Reference

`camou` is the stealth agentic browser CLI powered by **Camoucat v159** (anti-detect Firefox) with zero DOM mutation.

## When to Use `camou` vs `obx`

- Use **`obx`** for fast everyday scraping, bulk `crawl`, `map`, `batch`, and `search`.
- Use **`camou`** when a target has **WAF / anti-bot protection** (Cloudflare, DataDome, Akamai, Turnstile) or requires **stateful interactive browsing** (clicking, filling forms, SPAs, multi-tab flows, visual grounding, auth/cookies).

## Core Workflow (Zero DOM Mutation)

```bash
# 1. Open URL in a warm named session (auto-starts daemon, 10m idle timeout)
camou --session s1 open https://example.org

# 2. Inspect interactive elements with compact @eN refs (no DOM attributes injected)
camou --session s1 snapshot --interactive

# 3. Act using @eN refs or CSS selectors — or batch multiple steps in 1 call
camou --session s1 act '[
  {"type": "fill", "target": "@e1", "text": "hello"},
  {"type": "click", "target": "@e2"},
  {"type": "wait", "text": "Results"},
  {"type": "snapshot", "interactive_only": true}
]' --json

# 4. Read clean Markdown (prompt-injection sanitized by default)
camou --session s1 read --sanitize mark --redact-pii --query "pricing"

# 5. Visual grounding (PNG overlay via Pillow, zero DOM mutation)
camou --session s1 shot --annotate -o /tmp/camou/runs/view.png
camou --session s1 shot --ref @e1 -o /tmp/camou/runs/el.png

# 6. Multi-tab & recon
camou --session s1 tabs new https://example.com
camou --session s1 tabs list
camou --session s1 tabs switch 0
camou --session s1 recon --limit 50

# 7. Save state and close cleanly
camou --session s1 state save /tmp/camou/state.json
camou --session s1 close
```

## One-Shot Stealth Read

```bash
# Reads one WAF-protected URL and exits (no daemon left running)
camou read https://example.org --json
camou read https://example.org --full
```

## Commands & Flags

- **Global flags:** `--session <name>` (default `default`), `--json`, `--state <path>`, `--headed`, `--os <windows|macos|linux>`, `--proxy <url>`, `--geoip`, `--humanize`, `--idle-timeout <sec>`
- **Lifecycle:** `open <url>`, `close [--all]`, `sessions`, `tabs [list|new [url]|switch <idx>|close [idx]]`, `doctor`
- **Observe:** `snapshot [--scope CSS] [--interactive] [--timeout MS]`, `read [url] [--query Q] [--sanitize mark|strip|off] [--redact-pii] [--strip-data-uri] [--formats ...] [--full]`, `shot [-o PATH] [--annotate] [--full-page] [--ref @eN | --selector CSS]`, `recon [--limit N]`
- **Act:** `click <target> [--no-heal]`, `fill <target> <text> [--no-heal]`, `press <target> <key>`, `select <target> <value>`, `scroll [down|up] [--amount N]`, `wait [--ms N] [--selector CSS] [--text STR] [--text-gone STR] [--url PAT] [--timeout MS]`, `eval <js> [--main-world]`, `act <json|@file|->`
- **State:** `state save <path>`

## Envelope, Exit Codes & Spill

- `--json` returns `{"ok": bool, "command": str, "version": str, "data": ..., "errors": [...], "warnings": [...]}`.
- Exit codes: `0` success, `1` runtime error, `2` invalid usage, `3` partial batch or `botBlock` detected (`data.metadata.botBlock.blocked == true`).
- Human `read` output over 10,000 chars spills full content to `/tmp/camou/runs/` (override via `CAMOU_RUN_DIR`) — read or grep the printed path instead of re-fetching.
- **SSE gotcha:** pages with persistent event streams (e.g. `/api/events`) never reach `networkidle`; `camou` defaults to `domcontentloaded` + explicit `wait`.

## Python SDK

For stealth bulk crawling (`crawl_site`, `batch_scrape`, `map_domain`, `SqliteFrontier`), use the isolated venv directly:

```bash
source ~/camou-plus/env.sh
~/camou-plus/.venv/bin/python script.py
```
