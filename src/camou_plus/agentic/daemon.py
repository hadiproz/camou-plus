"""Named local browser sessions over newline-delimited JSON-RPC."""

import fcntl
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .session import CamouSession

_ROOT = Path("/tmp/camou/sessions")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_METHODS = {"click", "fill", "press", "select", "hover", "scroll", "wait", "eval", "read", "shot", "save_state", "act"}
_TABS = {"tabs_list": "list_tabs", "tabs_new": "new_tab", "tabs_switch": "switch_tab", "tabs_close": "close_tab"}
_CHILDREN: dict[str, subprocess.Popen] = {}


def _paths(name):
    if not _NAME.fullmatch(name):
        raise ValueError(f"Invalid session name: {name!r}")
    return _ROOT / f"{name}.sock", _ROOT / f"{name}.json"


@contextmanager
def _registry():
    # Serialize registration and stale cleanup without persistent lock files.
    _ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if _ROOT.is_symlink() or _ROOT.stat().st_uid != os.getuid() or _ROOT.stat().st_mode & 0o077:
        raise PermissionError(f"Expected a private session directory: {_ROOT}")
    fd = os.open(_ROOT, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _remove(name):
    for path in _paths(name):
        path.unlink(missing_ok=True)


def _lookup(name):
    sock, meta = _paths(name)
    child = _CHILDREN.get(name)
    if child and child.poll() is not None:
        del _CHILDREN[name]
    try:
        info = json.loads(meta.read_text())
        pid = info["pid"]
        if isinstance(pid, int) and pid > 0 and sock.is_socket():
            os.kill(pid, 0)
            return info
    except (FileNotFoundError, ProcessLookupError, ValueError, OverflowError, KeyError, TypeError):
        pass
    _remove(name)
    return None


def list_sessions() -> list[dict]:
    with _registry():
        for name, child in list(_CHILDREN.items()):
            if child.poll() is not None:
                del _CHILDREN[name]
        names = {p.stem for p in _ROOT.iterdir() if p.suffix in {".json", ".sock"} and _NAME.fullmatch(p.stem)}
        return [info for name in sorted(names) if (info := _lookup(name))]


def _send(stream, obj):
    stream.sendall(json.dumps(obj, allow_nan=False, default=os.fspath).encode() + b"\n")


def _receive(stream, limit=-1):
    with stream.makefile("rb") as reader:
        line = reader.readline(limit)
    if not line.endswith(b"\n"):
        raise ValueError("Incomplete or oversized RPC message")
    return json.loads(line)


class DaemonClient:
    def __init__(self, name: str, timeout: float = 60):
        self.name = name
        self.socket_path, self.metadata_path = _paths(name)
        self.timeout = timeout
        self.process = _CHILDREN.get(name)

    def call(self, method: str, **params) -> Any:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(self.timeout)
            conn.connect(str(self.socket_path))
            _send(conn, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            response = _receive(conn)
        if "error" in response:
            raise RuntimeError(response["error"]["message"])
        if method == "close" and self.process is not None:
            self.process.wait(timeout=self.timeout)
            _CHILDREN.pop(self.name, None)
        return response["result"]

    def close(self):
        return self.call("close")


def _dispatch(session, method, params):
    if method == "ping":
        return {"pid": os.getpid(), "url": session.page.url}
    if method == "open":
        return {"url": session.goto(**params)}
    if method == "snapshot":
        return asdict(session.snapshot(**params))
    if method in _TABS:
        return getattr(session, _TABS[method])(**params)
    if method == "read" and "url" in params:
        session.goto(params.pop("url"))
    if method == "recon":
        log = session.network_log(**params)
        return {"network": log, "network_log": log, "console": session.console_log(**params),
                "links": session.read(formats=["links"])["links"],
                "endpoints": list(dict.fromkeys(item["url"] for item in log))}
    if method in _METHODS:
        return getattr(session, method)(**params)
    raise ValueError(f"Unknown session method: {method!r}")


def _serve(server, session, info, idle):
    meta = _paths(info["name"])[1]
    deadline = time.monotonic() + idle
    while (remaining := deadline - time.monotonic()) > 0:
        server.settimeout(remaining)
        try:
            conn, _ = server.accept()
        except TimeoutError:
            return
        with conn:
            conn.settimeout(max(0.01, min(5, deadline - time.monotonic())))
            reply = {"jsonrpc": "2.0", "id": None}
            closing = False
            try:
                request = _receive(conn, 4 * 1024 * 1024)
                reply["id"] = request.get("id")
                method = request["method"]
                closing = method == "close"
                if closing:
                    session.close()
                    with _registry():
                        _remove(info["name"])
                    reply["result"] = True
                else:
                    reply["result"] = _dispatch(session, method, request.get("params", {}))
            except Exception as exc:
                reply["error"] = {"code": -32000, "message": f"{type(exc).__name__}: {exc}"}
            if not closing and reply["id"] is not None:
                info.update(url=session.page.url, last_active=time.time())
                with _registry():
                    meta.write_text(json.dumps(info))
                deadline = time.monotonic() + idle
            with suppress(OSError):
                try:
                    _send(conn, reply)
                except (TypeError, ValueError) as exc:
                    reply.pop("result", None)
                    _send(conn, {**reply, "error": {"code": -32603, "message": str(exc)}})
            if closing:
                return


def _run(fd):
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with socket.socket(fileno=fd) as ready, socket.socket(socket.AF_UNIX) as server:
        name, idle, options = _receive(ready)
        sock, meta = _paths(name)
        registered = False
        try:
            with _registry():
                if _lookup(name):
                    raise FileExistsError(f"Session already exists: {name}")
                server.bind(str(sock))
                registered = True
                now = time.time()
                info = dict(pid=os.getpid(), name=name, started_at=now, last_active=now, url="about:blank")
                meta.write_text(json.dumps(info))
            with CamouSession(**options) as session:
                server.listen(8)
                info["last_active"] = time.time()
                with _registry():
                    meta.write_text(json.dumps(info))
                _send(ready, {"pid": os.getpid()})
                ready.close()
                _serve(server, session, info, idle)
        except Exception as exc:
            if ready.fileno() == -1:
                raise
            _send(ready, {"error": str(exc)})
        finally:
            if registered:
                with _registry():
                    if meta.exists() and json.loads(meta.read_text())["pid"] == os.getpid():
                        _remove(name)


def start_session_daemon(name: str, idle_timeout: float | None = None, **options) -> DaemonClient:
    _paths(name)
    idle = float(os.getenv("CAMOU_SESSION_IDLE_SEC", "600") if idle_timeout is None else idle_timeout)
    if not math.isfinite(idle) or idle <= 0:
        raise ValueError("idle_timeout must be positive and finite")
    parent, child = socket.socketpair()
    with parent, child:
        command = "from camou_plus.agentic.daemon import _run; import sys; _run(int(sys.argv[1]))"
        process = subprocess.Popen([sys.executable, "-c", command, str(child.fileno())],
                                   pass_fds=(child.fileno(),), start_new_session=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child.close()
        parent.settimeout(60)
        try:
            _send(parent, [name, idle, options])
            response = _receive(parent)
            if "error" in response:
                process.wait(timeout=15)
                raise RuntimeError(response["error"])
        except BaseException:
            process.terminate()
            process.wait(timeout=15)
            raise
    _CHILDREN[name] = process
    return DaemonClient(name)


def stop_session(name: str) -> bool:
    with _registry():
        if not _lookup(name):
            return False
    return DaemonClient(name).close()


def stop_all_sessions() -> list[str]:
    return [item["name"] for item in list_sessions() if stop_session(item["name"])]
