# camou-plus

Phase 1 installs stable Camoucat `v159.0-beta.43` with bundled uBlock Origin,
the fpgen model, and a local launch check. The Bash wrappers direct Camoucore
to `.cache/` and `.config/` in this checkout through XDG environment variables.

## Quick start

Run from the repository root on Linux with Python 3.11–3.14.

```bash
scripts/setup.sh
bin/camou --version
bin/camou doctor
bin/camou doctor --json
```

Set `CAMOU_PYTHON` to select an interpreter. Use `scripts/setup.sh --recreate`
to rebuild `.venv/` and reuse the browser and model cache. The environment's
fpgen data directory links to `.cache/camoucat/fpgen`.

Camoucore 0.8.1 pairs with the `.45` prerelease. Its compatibility warning
is expected when using the stable `.43` build. Doctor reports warnings separately
and exits with status 1 if a check fails.

Source `env.sh` before importing `Camoucat`, `AsyncCamoucat`, or `get_paths`
from `camou_plus` or using the installed `camou` command.

```bash
source env.sh
pytest -v tests/test_phase1_smoke.py
```

`get_paths()` returns the project root, cache, config, and run directory.
Set `CAMOU_RUN_DIR` to override `/tmp/camou/runs`.

## Reading and interacting with pages

`bin/camou read URL` captures a page and exits. If the named session is already
open, it navigates that session instead. Omit the URL to read its active tab.
Human output previews the first 10,000 characters and saves longer Markdown in
the run directory. Use `--full` for complete output or `--json` for a structured
report. Exit codes are 0 for success, 1 for a runtime error, 2 for invalid usage,
and 3 for a partial batch or a blocked read.

```bash
bin/camou --session demo open https://example.org
bin/camou --session demo snapshot --interactive
bin/camou --session demo shot --ref @e1
bin/camou --session demo tabs new
bin/camou --session demo tabs switch 0
bin/camou --session demo act '[{"type":"wait","text":"Example"},{"type":"read"}]' --json
bin/camou --session demo close
```

Tab indices start at zero. Closing the last tab opens a blank tab. Snapshot
references belong to their tab and expire on navigation. `act` accepts an array
of action objects, `@file` or `-` for stdin. Each object specifies a `type` and
the arguments for that session method. A failure stops the batch and reports
the zero-based `step_index` alongside completed steps.
