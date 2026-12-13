"""Parse the camou command line without printing errors outside the JSON envelope."""

import argparse
import json
import math
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


class UsageError(ValueError):
    def __init__(self, message, command=None):
        super().__init__(message)
        self.command = command


class Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(allow_abbrev=False, **kwargs)

    def error(self, message):
        parts = self.prog.split()
        raise UsageError(f"{self.prog}: {message}", parts[1] if len(parts) > 1 else None)


def _number(value):
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a nonnegative integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative integer")
    return number


def _path(value):
    return str(Path(value).expanduser().absolute())


def _proxy(value):
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https", "socks4", "socks5"} or not parsed.hostname:
        raise argparse.ArgumentTypeError("expected a proxy URL")
    proxy = {"server": f"{parsed.scheme}://{parsed.netloc.split('@')[-1]}"}
    if parsed.username is not None:
        proxy.update(username=unquote(parsed.username), password=unquote(parsed.password or ""))
    return proxy


def _actions(value):
    if value == "-":
        value = sys.stdin.read()
    elif value.startswith("@"):
        value = Path(value[1:]).expanduser().read_text()
    try:
        actions = json.loads(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid action JSON: {exc}") from exc
    if not isinstance(actions, list) or not all(isinstance(step, dict) for step in actions):
        raise argparse.ArgumentTypeError("expected a JSON array of action objects")
    for step in actions:
        if step.get("type", step.get("action", step.get("method"))) == "shot":
            params = step.get("params", step)
            if isinstance(params, dict) and isinstance(params.get("path"), str):
                params["path"] = _path(params["path"])
    return actions


def parse(argv):
    common = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", help="Emit a JSON report")
    common.add_argument("--session", help="Named browser session (default: default)")
    common.add_argument("--state", type=_path, help="Load browser storage state on launch")
    common.add_argument("--headed", action="store_true")
    common.add_argument("--os", choices=("windows", "macos", "linux"))
    common.add_argument("--proxy", type=_proxy, metavar="URL")
    common.add_argument("--geoip", action="store_true")
    common.add_argument("--humanize", action="store_true")
    common.add_argument("--idle-timeout", type=float, metavar="SEC")
    parser = Parser(prog="camou", parents=[common])
    parser.add_argument("--version", action="store_true")
    commands = parser.add_subparsers(dest="command")

    def command(name, help, group=commands):
        return group.add_parser(name, parents=[common], help=help)

    command("doctor", "Check storage and launch Camoucat")
    command("open", "Start or reuse a session and navigate").add_argument("url")
    command("close", "Stop a session").add_argument("--all", action="store_true")
    command("sessions", "List active sessions")
    tabs = command("tabs", "Manage tabs").add_subparsers(dest="tab_command")
    command("list", "Show tabs", tabs)
    command("new", "Open a tab", tabs).add_argument("url", nargs="?")
    command("switch", "Activate a tab", tabs).add_argument("index", type=_number)
    command("close", "Close a tab", tabs).add_argument("index", nargs="?", type=_number)
    snapshot = command("snapshot", "Show the accessibility tree with element references")
    snapshot.add_argument("--scope", default="body")
    snapshot.add_argument("--interactive", dest="interactive_only", action="store_true")
    snapshot.add_argument("--timeout", type=_number)
    read = command("read", "Extract a URL or the current page")
    read.add_argument("url", nargs="?")
    read.add_argument("--query")
    read.add_argument("--sanitize", choices=("mark", "strip", "off"), dest="sanitize_for_ai")
    read.add_argument("--redact-pii", action="store_true")
    read.add_argument("--strip-data-uri", dest="remove_base64_images", action="store_true")
    read.add_argument("--formats", nargs="+", default=["markdown"])
    read.add_argument("--full", action="store_true")
    shot = command("shot", "Save a page or element PNG")
    shot.add_argument("-o", "--output", dest="path", type=_path)
    shot.add_argument("--annotate", action="store_true")
    shot.add_argument("--full-page", action="store_true")
    target = shot.add_mutually_exclusive_group()
    target.add_argument("--ref")
    target.add_argument("--selector")
    command("recon", "Show network and console events").add_argument("--limit", type=_number, default=100)
    for name, arg in (("click", None), ("fill", "text"), ("press", "key"), ("select", "value")):
        action = command(name, f"{name.title()} using a selector or reference")
        action.add_argument("target")
        if arg:
            action.add_argument(arg)
        if name in ("click", "fill"):
            action.add_argument("--no-heal", dest="heal", action="store_false")
    scroll = command("scroll", "Scroll the page")
    scroll.add_argument("direction", nargs="?", choices=("up", "down"), default="down")
    scroll.add_argument("--amount", type=_number, default=600)
    wait = command("wait", "Wait for a delay or page conditions")
    wait.add_argument("--ms", dest="milliseconds", type=_number)
    for option in ("selector", "text", "text-gone", "url"):
        wait.add_argument(f"--{option}")
    wait.add_argument("--timeout", type=_number, default=30000)
    evaluate = command("eval", "Evaluate JavaScript on the active page")
    evaluate.add_argument("script", metavar="js")
    evaluate.add_argument("--main-world", action="store_true")
    command("act", "Run a batch of actions").add_argument("actions", type=_actions, metavar="JSON|@FILE|-")
    state = command("state", "Manage browser storage state").add_subparsers(required=True)
    command("save", "Save storage state", state).add_argument("path", type=_path)

    args = parser.parse_args(argv)
    if args.version and not args.command:
        args.command = "version"
    elif args.version or not args.command:
        parser.error("choose a command or --version")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", getattr(args, "session", "default")):
        parser.error("invalid session name")
    idle = getattr(args, "idle_timeout", None)
    if idle is not None and (idle <= 0 or not math.isfinite(idle)):
        parser.error("--idle-timeout must be positive and finite")
    if args.command == "shot":
        if args.ref is not None and not re.fullmatch(r"@e[1-9]\d*", args.ref):
            shot.error("expected a reference such as @e1")
        if (args.ref or args.selector) and (args.full_page or args.annotate):
            shot.error("element captures cannot use --full-page or --annotate")
    if args.command == "read":
        from .utils.options import normalize_formats
        args.formats = [fmt for item in args.formats for fmt in item.split(",")]
        try:
            normalize_formats(args.formats)
        except ValueError as exc:
            read.error(str(exc))
    return args
