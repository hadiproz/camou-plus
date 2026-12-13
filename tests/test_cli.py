"""Drive the real executable against the loopback fixture server."""

import json
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image

from camou_plus import __version__

CLI = Path(__file__).resolve().parents[1] / "bin/camou"


def invoke(*args, code=0, stdin=None):
    result = subprocess.run([CLI, *args], input=stdin, text=True, capture_output=True, timeout=90)
    assert result.returncode == code, (args, result.stdout, result.stderr)
    return result


def report(*args, **kwargs):
    result = invoke(*args, "--json", **kwargs)
    payload = json.loads(result.stdout)
    assert set(payload) == {"ok", "command", "version", "data", "errors", "warnings"}
    assert payload["version"] == __version__ and payload["ok"] == (result.returncode == 0)
    assert isinstance(payload["errors"], list) and isinstance(payload["warnings"], list)
    return payload


def test_version_and_doctor():
    assert invoke("--version").stdout.strip() == f"camou {__version__}"
    assert report("doctor")["data"]["webdriver"] is False


@pytest.mark.parametrize("args", [("unknown",), ("fill", "#field"), ("wait", "--ms", "-5"),
                                  ("shot", "--ref", "@e1", "--selector", "input"), ("act", "{}"),
                                  ("read", "--formats", "bad"), ("tabs", "switch", "-1"), ("open", "bad")])
def test_invalid_usage(args):
    assert invoke(*args, code=2).stderr
    assert report(*args, code=2)["errors"]


def test_one_shot_reads(origin, tmp_path, monkeypatch):
    name = f"once-{uuid4().hex}"
    monkeypatch.setenv("CAMOU_RUN_DIR", str(tmp_path))
    args = ("--session", name, "read")
    doc = report(*args, origin + "/contact", "--redact-pii", "--query", "orchid", "--sanitize", "strip",
                 "--formats", "markdown", "links")["data"]
    assert "[REDACTED_EMAIL]" in doc["markdown"] and "Unrelated" not in doc["markdown"]
    assert doc["links"] == [] and "html" not in doc
    hidden = report(*args, origin + "/inject", "--sanitize", "strip")["data"]["markdown"]
    assert "CSS hidden" not in hidden and "Genuine" in hidden
    stripped = report(*args, origin + "/data-img", "--strip-data-uri")["data"]["markdown"]
    assert "Inline graphic" in stripped and "data:image/" not in stripped
    long_url = origin + "/long"
    preview, path = invoke(*args, long_url).stdout.split("\nFull output saved: ")
    saved = Path(path.strip())
    assert saved.parent == tmp_path and saved.name.endswith("-read.md")
    content = saved.read_text()
    assert len(content) > 12000 and preview == content[:10_000]
    assert invoke(*args, long_url, "--full").stdout == content + "\n"
    assert report(*args, long_url)["data"]["markdown"] == content
    assert list(tmp_path.iterdir()) == [saved]
    assert not any(item["name"] == name for item in report("sessions")["data"])
    assert report(*args, code=1)["errors"]


def test_blocked_read(origin):
    blocked = report("--session", f"blocked-{uuid4().hex}", "read", origin + "/blocked", code=3)
    assert blocked["data"]["metadata"]["botBlock"]["blocked"] is True


def test_session_workflow(origin, tmp_path, monkeypatch):
    name = f"cli-{uuid4().hex}"
    monkeypatch.setenv("CAMOU_RUN_DIR", str(tmp_path))
    base = Path("/tmp/camou/sessions") / name

    def run(*args, **kwargs):
        return report("--session", name, *args, **kwargs)["data"]

    url = origin + "/form"
    try:
        assert json.loads(invoke("--json", "open", url, "--session", name, "--idle-timeout", "90").stdout)["ok"]
        info = next(item for item in run("sessions") if item["name"] == name)
        assert info["url"] == url and base.with_suffix(".sock").is_socket()
        assert base.with_suffix(".json").is_file()
        snap = run("snapshot", "--scope", "main", "--interactive")
        assert snap["refs"]["@e1"]["role"] == "textbox"
        t0 = time.monotonic()
        run("snapshot", "--scope", "#does-not-exist", "--timeout", "300", code=1)
        assert time.monotonic() - t0 < 5.0
        assert run("tabs", "new", origin + "/log")["index"] == 1
        assert [tab["active"] for tab in run("tabs", "list")] == [False, True]
        assert run("tabs", "switch", "0")["url"] == url
        run("tabs", "close", "1")
        assert len(run("tabs")) == 1
        steps = [{"type": "fill", "target": "@e1", "text": "Taylor"},
                 {"type": "click", "target": "#btn"}, {"type": "wait", "text": "clicked", "timeout": 3000}]
        batch = run("act", json.dumps(steps))
        assert len(batch["steps"]) == batch["completed"] == batch["total"] == 3
        run("wait", "--text-gone", "idle", "--url", "*/form", "--selector", "#out", "--timeout", "3000")
        run("wait", "--text", "absent", "--timeout", "100", code=1)
        assert run("eval", "document.querySelector('#custname').value") == "Taylor"
        assert run("eval", "document.title", "--main-world") == "Form Page"
        run("fill", "#custname", "Robin", "--no-heal")
        run("press", "#custname", "Tab")
        assert run("select", "#sel", "b") == ["b"]
        run("click", "#btn", "--no-heal")
        run("scroll", "up", "--amount", "50")
        assert run("eval", "document.querySelector('#custname').value") == "Robin"
        annotated = run("shot", "--annotate")
        element = run("shot", "--ref", "@e1", "-o", tmp_path / "element.png")
        assert annotated["refs_drawn"] > 0 and element["width"] < annotated["width"]
        for shot in (annotated, element):
            assert Path(shot["path"]).parent == tmp_path
            with Image.open(shot["path"]) as image:
                assert image.format == "PNG" and image.size == (shot["width"], shot["height"])
                image.verify()
        events = run("recon")
        assert {url, origin + "/log"} <= {entry["url"] for entry in events["network"] if entry["status"] == 200}
        messages = [event["text"] for event in events["console"]]
        assert "Form ready" in messages and messages.count("Second tab ready") == 1
        assert any(e["type"] == "pageerror" and "Fixture page error" in e["text"] for e in events["console"])
        assert run("recon", "--limit", "0")["console"] == []
        state = tmp_path / "state.json"
        run("state", "save", state)
        assert {"cookies", "origins"} <= json.loads(state.read_text()).keys()
        doc = run("read")
        assert "clicked" in doc["markdown"] and doc["metadata"]["statusCode"] == 200
        actions = tmp_path / "steps.json"
        actions.write_text(json.dumps([{"action": "snapshot"}, {"action": "wait", "ms": 1}]))
        assert run("act", f"@{actions}")["steps"][0]["result"]["title"] == "Form Page"
        failed = run("act", "-", stdin='[{"type":"read"},{"type":"close"},{"type":"click"}]', code=3)
        assert failed["completed"] == failed["step_index"] == 1 and failed["total"] == 3
        assert run("read", origin + "/blocked", code=3)["metadata"]["botBlock"]["blocked"]
    finally:
        run("close")
    assert not base.with_suffix(".sock").exists() and not base.with_suffix(".json").exists()
    deadline = time.monotonic() + 10
    while Path(f"/proc/{info['pid']}").exists():
        assert time.monotonic() < deadline, "Daemon did not exit"
        time.sleep(0.05)
