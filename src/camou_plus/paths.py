"""Project directories shared by the CLI and library callers."""

import os
from pathlib import Path


def get_paths() -> dict[str, Path]:
    root = Path(os.environ.get("CAMOU_PLUS_ROOT", Path(__file__).resolve().parents[2]))
    root = root.expanduser().resolve()
    return {
        "root": root,
        "cache": root / ".cache",
        "config": root / ".config",
        "run_dir": Path(os.environ.get("CAMOU_RUN_DIR", "/tmp/camou/runs")).expanduser(),
    }
