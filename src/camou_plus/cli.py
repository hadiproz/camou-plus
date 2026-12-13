"""Command-line health checks for the local Camoucat installation."""

import argparse
import json
import os
import platform
import sys
import warnings
from contextlib import redirect_stdout
from importlib.metadata import version
from pathlib import Path

from . import __version__, get_paths


def check_browser(data: dict) -> None:
    from camoucore.camoucat import Camoucat, DefaultAddons
    from camoucore.camoucat.addons import get_addon_path
    from camoucore.camoucat.pkgman import (
        INSTALL_DIR,
        camoucat_path,
        installed_verstr,
        launch_path,
    )
    from camoucore.geolocation import GEOIP_DIR

    cache = get_paths()["cache"]
    for name, path in (("install_dir", INSTALL_DIR), ("geoip_dir", GEOIP_DIR)):
        data[name] = str(path)
        if cache not in path.resolve().parents:
            raise ValueError(f"{path} is outside {cache}. Run bin/camou or source env.sh.")

    browser_dir = camoucat_path(download_if_missing=False)
    executable = Path(launch_path(browser_dir))
    data["browser_version"] = installed_verstr()
    data["executable"] = str(executable)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise OSError(f"Cannot execute {executable}")
    addon = Path(get_addon_path(DefaultAddons.UBO.name, executable))
    data["ubo"] = str(addon)
    if not (addon / "manifest.json").is_file():
        raise FileNotFoundError(f"Missing bundled uBlock Origin at {addon}")

    with Camoucat(headless=True) as browser:
        data["webdriver"] = browser.new_page().evaluate("navigator.webdriver")
    if data["webdriver"] is not False:
        raise RuntimeError("Expected navigator.webdriver to be false")


def doctor() -> dict:
    data = {"python": platform.python_version()}
    errors = []
    # Keep dependency messages separate from the machine-readable report.
    with redirect_stdout(sys.stderr), warnings.catch_warnings(record=True) as notices:
        try:
            if not (3, 11) <= sys.version_info < (3, 15):
                raise RuntimeError("Python 3.11 through 3.14 required")
            data["camoucore"] = version("camoucore")
            data["playwright"] = version("playwright")
            if data["camoucore"] != "0.8.1":
                raise RuntimeError("Expected camoucore 0.8.1")
            check_browser(data)
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

    return {
        "ok": not errors,
        "command": "doctor",
        "version": __version__,
        "data": data,
        "errors": errors,
        "warnings": [str(item.message) for item in notices],
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="camou")
    parser.add_argument("--version", action="version", version=f"camou {__version__}")
    commands = parser.add_subparsers(required=True)
    health = commands.add_parser("doctor", help="Check storage and launch Camoucat")
    health.add_argument("--json", action="store_true", help="Emit a JSON report")
    args = parser.parse_args()

    report = doctor()
    if args.json:
        print(json.dumps(report))
    else:
        for key, value in report["data"].items():
            print(f"{key}: {value}")
        for message in report["warnings"]:
            print(f"Warning: {message}", file=sys.stderr)
        for message in report["errors"]:
            print(f"Error: {message}", file=sys.stderr)
        print("Doctor passed" if report["ok"] else "Doctor failed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
