"""Command-line interface for one-shot captures and named browser sessions."""

import json
import os
import platform
import sys
import time
import warnings
from contextlib import redirect_stdout
from importlib.metadata import version
from pathlib import Path

from . import __version__, get_paths
from ._cli_args import UsageError, parse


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


def _execute(command, params):
    if command == "version":
        return __version__

    from .agentic.daemon import (DaemonClient, list_sessions, start_session_daemon,
                                 stop_all_sessions, stop_session)

    name = params.pop("session", "default")
    idle = params.pop("idle_timeout", None)
    state = params.pop("state", None)
    launch = {key: params.pop(key) for key in ("os", "proxy", "geoip", "humanize") if key in params}
    launch["headless"] = not params.pop("headed", False)
    if command == "sessions":
        return list_sessions()
    if command == "close":
        return stop_all_sessions() if params["all"] else stop_session(name)

    client = DaemonClient(name)
    active = any(item["name"] == name for item in list_sessions())
    if command in {"open", "tabs"} and params.get("url") is not None:
        from .utils.url_filter import valid_url
        if not valid_url(params["url"]) and not params["url"].startswith(("about:", "data:", "file:")):
            raise UsageError(f"Invalid URL: {params['url']}")
    if command == "read":
        url = params.pop("url")
        if url is not None:
            from .utils.url_filter import valid_url
            if not valid_url(url):
                raise UsageError(f"Invalid URL: {url}")
            if not active:
                from . import Camoucat, scrape_url
                with Camoucat(**launch) as browser:
                    return scrape_url(url, browser=browser, storage_state=state, **params)
            params["url"] = url
    if not active:
        if command != "open":
            raise RuntimeError(f"No active session named {name!r}. Start one with camou open <url>.")
        client = start_session_daemon(name, idle_timeout=idle, storage_state=state,
                                      main_world_eval=True, **launch)
        try:
            return client.call("open", **params)
        except Exception:
            client.close()
            raise

    if command == "tabs":
        command = "tabs_" + (params.pop("tab_command") or "list")
    elif command == "state":
        command = "save_state"
    elif command == "eval" and params.pop("main_world"):
        params["script"] = "mw:" + params["script"]
    elif command == "wait":
        budget = params["timeout"] + (params["milliseconds"] or 0)
        client.timeout = budget / 1000 + 30 if params["timeout"] else None
    elif command == "act":
        # Each action has its own timeout. A whole batch can outlive the default RPC timeout.
        client.timeout = None
    return client.call(command, **params)


def _human(report, full):
    command, data = report["command"], report["data"]
    if command == "version":
        print(f"camou {data}")
    elif command == "doctor":
        for key, value in data.items():
            print(f"{key}: {value}")
        print("Doctor passed" if report["ok"] else "Doctor failed")
    elif command == "snapshot":
        print(data["tree"])
    elif command == "read" and ("markdown" in data or "text" in data):
        content = data.get("markdown", data.get("text"))
        if len(content) > 10_000 and not full:
            path = get_paths()["run_dir"] / f"{time.time_ns()}-read.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            print(content[:10_000])
            print(f"Full output saved: {path}")
        else:
            print(content)
    elif command == "shot":
        print(data["path"])
    elif isinstance(data, str):
        print(data)
    elif data is not None:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def main() -> int:
    # Browser drivers create temporary profiles and artifacts in the system temp directory.
    temp = Path("/tmp/camou")
    temp.mkdir(mode=0o700, exist_ok=True)
    if temp not in Path(os.getenv("TMPDIR", "/tmp")).resolve().parents:
        os.environ["TMPDIR"] = str(temp)
    argv = sys.argv[1:]
    machine = "--json" in argv
    command = next((arg for arg in argv if not arg.startswith("-")), "camou")
    report = dict(ok=False, command=command, version=__version__, data=None, errors=[], warnings=[])
    code = 0
    try:
        args = vars(parse(argv))
        command = report["command"] = args.pop("command")
        machine = args.pop("json", False)
        args.pop("version")
        full = args.pop("full", False)
        if command == "doctor":
            report = doctor()
            code = 0 if report["ok"] else 1
        else:
            with redirect_stdout(sys.stderr), warnings.catch_warnings(record=True) as notices:
                data = report["data"] = _execute(command, args)
            report["warnings"] = [str(item.message) for item in notices]
            if command == "read" and data["metadata"].get("botBlock", {}).get("blocked"):
                report["warnings"].append("Bot block detected. Page content may be incomplete.")
                code = 3
            if command == "act" and "error" in data:
                report["errors"].append(data["error"])
                code = 3 if data["completed"] else 1
            report["ok"] = code == 0
        if not machine:
            _human(report, full)
    except Exception as exc:
        code = 2 if isinstance(exc, UsageError) else 1
        if isinstance(exc, UsageError) and exc.command:
            report["command"] = exc.command
        report["ok"] = False
        report["errors"].append(str(exc))
    if machine:
        print(json.dumps(report))
    else:
        for message in report["warnings"]:
            print(f"Warning: {message}", file=sys.stderr)
        for message in report["errors"]:
            print(f"Error: {message}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
