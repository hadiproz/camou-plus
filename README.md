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
