import json
import os
import socket
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from camou_plus import (
    AsyncCamouSession, CamouSession, DaemonClient, HealingStore, capture_annotated_screenshot,
    click_with_healing, fill_with_healing, list_sessions, resolve_ref, start_session_daemon,
    stop_session, take_snapshot,
)

AUDIT = """() => {
    window.changes = [];
    window.clicks = [];
    document.addEventListener('click', e => clicks.push([e.target.id, e.isTrusted]));
    new MutationObserver(records => changes.push(...records.map(r => [r.type, r.attributeName])))
        .observe(document, {subtree:true, attributes:true, childList:true, characterData:true});
}"""
RENAME = """() => {
    for (const id of ['field', 'save']) {
        const control = document.getElementById(id);
        control.className = 'new';
        control.id = 'new-' + id;
    }
}"""


@pytest.fixture
def session(tmp_path):
    with CamouSession(healing_db=tmp_path / "controls.db", humanize=False) as current:
        yield current


def test_snapshot_and_external_png_without_dom_mutations(origin, session, tmp_path):
    session.goto(origin + "/controls")
    session.eval(AUDIT)
    snapshot = session.snapshot()
    assert snapshot.title == "Controls" and snapshot.url == origin + "/controls"
    assert snapshot.refs["@e3"].name == "Customer: Name"
    assert snapshot.refs["@e5"].disabled and snapshot.refs["@e5"].checked
    assert snapshot.refs["@e6"].expanded
    assert [snapshot.refs[ref].nth for ref in ("@e1", "@e2")] == [0, 1]
    assert snapshot.tree.count("[ref=") == len(snapshot.refs)
    for ref, expected in (("@e1", "first"), ("@e2", "second")):
        assert resolve_ref(session.page, snapshot, ref).get_attribute("id") == expected
        session.click(ref)
    assert session.eval("clicks") == [["first", True], ["second", True]]
    session.fill("@e3", "Taylor")
    session.fill("@e4", "Unnamed")
    assert session.page.locator("#field").input_value() == "Taylor"
    assert session.page.locator("#empty").input_value() == "Unnamed"
    shot = session.shot(annotate=True)
    path = Path(shot["path"])
    try:
        assert path.parent == Path("/tmp/camou/runs") and shot["refs_drawn"] > 0
        with Image.open(path) as image:
            assert image.format == "PNG" and image.size == (shot["width"], shot["height"])
            image.verify()
    finally:
        path.unlink()
    session.shot(tmp_path / "ref.png", ref="@e1")
    session.shot(tmp_path / "selector.png", selector="#field")
    assert session.eval("changes") == []
    assert session.page.locator("[data-camoufox-idx], [data-camou-ref]").count() == 0


def test_scoped_refs_and_navigation(origin, session):
    session.goto(origin + "/controls")
    snap = session.snapshot("section", interactive_only=True)
    assert list(snap.refs) == ["@e1"] and len(snap.tree.splitlines()) == 1
    assert resolve_ref(session.page, snap, "@e1").get_attribute("id") == "second"
    with pytest.raises(KeyError, match="@e2"):
        session.click("@e2")
    session.click("a")
    session.wait(selector="h1")
    with pytest.raises(ValueError, match="snapshot"):
        session.click("@e1")
    assert "Alpha page body" in session.read()["markdown"]


def test_full_page_annotation_after_scroll(origin, session, tmp_path):
    session.goto(origin + "/controls")
    session.snapshot("#bottom")
    session.scroll(amount=3000)
    assert session.eval("scrollY") > 0
    control = session.page.locator("#bottom").bounding_box()
    y = round(control["y"] + session.eval("scrollY"))
    shot = session.shot(tmp_path / "full.png", annotate=True, full_page=True)
    assert shot["refs_drawn"] == 1
    with Image.open(shot["path"]) as image:
        assert image.getpixel((round(control["x"]), y))[:3] == (0, 76, 202)


def test_primary_and_healed_interactions(origin, session, tmp_path):
    session.goto(origin + "/controls")
    page = session.page
    db = tmp_path / "healing.db"
    with HealingStore(db) as store:
        assert not click_with_healing(page, "#save", store)["healed"]
        assert not fill_with_healing(page, "#field", "Private input", store)["healed"]
    session.eval(RENAME)
    session.eval(AUDIT)
    with HealingStore(db) as store:
        opts = {"store": store, "timeout": 350}
        click = click_with_healing(page, "#save", **opts)
        fill = fill_with_healing(page, "#field", "Recovered", **opts)
        assert click["healed"] and click["matched_tag"] == "button" and click["confidence"] >= 0.75
        assert fill["healed"] and fill["matched_role"] == "textbox"
        assert page.locator("#new-field").input_value() == "Recovered"
        assert click_with_healing(page, "#lost", hint={"role": "button", "text": "Save"}, **opts)["healed"]
        events = session.eval("clicks")
        assert events[0] == events[-1] == ["new-save", True]
        assert events[1:-1] in ([], [["new-field", True]])
        for name in ("Choose", "Missing"):
            with pytest.raises(PlaywrightTimeout, match="missing"):
                click_with_healing(page, "#missing", hint={"text": name}, **opts)
        assert session.eval("clicks") == events
        assert session.eval("changes") == []
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        for row in conn.execute("SELECT fingerprint FROM fingerprints"):
            assert "Private input" not in row[0] and "Recovered" not in row[0]
            assert set(json.loads(row[0])) == {"tag", "role", "name", "text", "aria_label", "placeholder",
                                               "href_path", "parent_tag", "classes"}
    conn.close()


def test_expired_fingerprints_are_vacuumed_on_open(tmp_path):
    path = tmp_path / "ttl.db"
    with HealingStore(path) as store:
        store.put("expired", {"text": "x" * 100000})
        store.put("kept", {"tag": "button"})
    with sqlite3.connect(path) as db:
        db.execute("UPDATE fingerprints SET updated_at=? WHERE key='expired'", (time.time() - 15 * 86400,))
        pages = db.execute("PRAGMA page_count").fetchone()[0]
    db.close()
    with HealingStore(path) as store:
        assert store.get("expired") is None and store.get("kept") == {"tag": "button"}
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA page_count").fetchone()[0] < pages
        assert db.execute("PRAGMA freelist_count").fetchone()[0] == 0
    db.close()


def test_state_read_and_network_log(origin, session, tmp_path):
    session.goto(origin + "/", wait_until="load")
    session.wait(selector='img[alt="Alpha"]')
    doc = session.read()
    assert origin + "/page-a" in doc["links"] and "Fixture Home" in doc["html"]
    assert any(e["classification"] == "asset" and e["status"] == 200 for e in session.network_log())
    assert session.network_log(0) == []
    session.goto(origin + "/inject")
    doc = session.read(sanitize_for_ai=True)
    assert "CSS hidden" not in doc["markdown"] and not doc["metadata"]["botBlock"]["blocked"]
    session.goto(origin + "/blocked")
    assert session.read()["metadata"]["botBlock"]["blocked"]
    session.goto(origin + "/contact")
    markdown = session.read(redact_pii=True, query="orchid")["markdown"]
    assert "[REDACTED_EMAIL]" in markdown and "Unrelated" not in markdown
    with pytest.raises(ValueError, match="main_world_eval"):
        session.eval("mw:document.title")
    session.eval("localStorage.setItem('theme', 'blue')")
    state = tmp_path / "state.json"
    session.save_state(state)
    assert json.loads(state.read_text())["origins"][0]["localStorage"] == [{"name": "theme", "value": "blue"}]


@pytest.mark.asyncio
async def test_async_session(origin, tmp_path):
    state = tmp_path / "async.json"
    initial = {"cookies": [], "origins": [{"origin": origin, "localStorage": [{"name": "theme", "value": "dark"}]}]}
    state.write_text(json.dumps(initial))
    async with AsyncCamouSession(storage_state=state, healing_db=tmp_path / "async.db", humanize=False) as s:
        await s.goto(origin + "/controls")
        assert await s.eval("localStorage.getItem('theme')") == "dark"
        await s.save_state(state)
        assert json.loads(state.read_text())["origins"] == initial["origins"]
        await s.wait(selector="#field")
        snap = await s.snapshot(interactive_only=True)
        await s.hover("@e2")
        await s.press("@e3", "Tab")
        await s.select(next(k for k, v in snap.refs.items() if v.role == "combobox"), "blue")
        assert await s.page.locator("#list").input_value() == "blue"
        await s.click("#save")
        await s.fill("#field", "Before")
        await s.eval(RENAME)
        s.page.set_default_timeout(500)
        assert (await s.click("#save"))["healed"]
        assert (await s.fill("#field", "After"))["healed"]
        assert await s.page.locator("#new-field").input_value() == "After"
        s.page.set_default_timeout(30000)
        assert (await s.shot(tmp_path / "async.png", annotate=True))["refs_drawn"] > 0
        await s.new_tab(origin + "/log")
        await s.wait(text="Event fixture", text_gone="Choose", url="*/log", timeout=3000)
        assert [tab["active"] for tab in await s.list_tabs()] == [False, True]
        assert any(event["text"] == "Second tab ready" for event in await s.console_log())
        await s.switch_tab(0)
        await s.close_tab(1)
        await s.wait(url="controls")
        assert (await s.shot(tmp_path / "async-ref.png", ref="@e1"))["width"] > 0
        assert (await s.read())["metadata"]["statusCode"] == 200
        await s.goto(origin + "/inject")
        doc = await s.read(sanitize_for_ai=True)
        assert "CSS hidden" not in doc["markdown"] and not doc["metadata"]["botBlock"]["blocked"]
        assert any(e["classification"] == "other" and e["url"] == origin + "/inject" for e in await s.network_log())


def test_named_session_daemon(origin, tmp_path):
    name = f"fixture-{uuid4().hex}"
    client = start_session_daemon(name, idle_timeout=30, healing_db=tmp_path / "daemon.db")
    try:
        assert client.call("ping")["pid"] == client.process.pid != os.getpid()
        with pytest.raises(RuntimeError, match="already exists"):
            start_session_daemon(name)
        url = origin + "/form"
        client.call("open", url=url)
        assert any(s["name"] == name and s["url"] == url for s in list_sessions())
        snap = client.call("snapshot")
        button = next(ref for ref, data in snap["refs"].items() if data["role"] == "button")
        client.call("fill", target="#custname", text="Taylor")
        client.call("press", target="#custname", key="Tab")
        client.call("select", target="#sel", value="b")
        client.call("hover", target=button)
        client.call("click", target=button)
        client.call("wait", selector="#out")
        assert "clicked" in DaemonClient(name).call("read")["markdown"]
        assert client.call("eval", script="document.querySelector('#custname').value") == "Taylor"
        assert url in client.call("recon")["endpoints"]
        client.call("scroll", direction="up")
        client.call("save_state", path=tmp_path / "daemon-state.json")
        assert (tmp_path / "daemon-state.json").is_file()
        assert client.call("shot", path=tmp_path / "daemon.png", annotate=True)["refs_drawn"] > 0
        with pytest.raises(RuntimeError, match="Unknown session method"):
            client.call("_attach")
    finally:
        client.call("close")
    assert client.process.returncode == 0
    assert not client.socket_path.exists() and not client.metadata_path.exists()
    assert not stop_session(name)


def test_daemon_idle_shutdown_and_stale_pruning():
    name = f"idle-{uuid4().hex}"
    client = start_session_daemon(name, idle_timeout=2.0, healing_db=":memory:")
    assert client.socket_path.is_socket() and client.metadata_path.exists()
    assert client.process.wait(timeout=15) == 0
    assert not client.socket_path.exists() and not client.metadata_path.exists()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(client.socket_path))
    client.metadata_path.write_text(json.dumps({"name": name, "pid": client.process.pid}))
    assert all(item["name"] != name for item in list_sessions())
    assert not client.socket_path.exists() and not client.metadata_path.exists()
    with pytest.raises(ValueError, match="Invalid session name"):
        DaemonClient("../bad")


def test_iframe_snapshot_and_refs(browser, origin, tmp_path):
    page = browser.new_page()
    try:
        page.goto(origin + "/iframe-host", wait_until="load")
        child = next(f for f in page.frames[1:] if "/iframe-child" in f.url)
        child.wait_for_selector("#child-btn")
        # Install MutationObserver inside the child iframe to verify zero DOM mutation
        child.evaluate("""() => {
            window.__muts = 0;
            new MutationObserver(rs => { window.__muts += rs.length; })
              .observe(document.documentElement, {attributes: true, childList: true, subtree: true});
        }""")
        snap = take_snapshot(page)
        assert "Inside child iframe" in snap.tree
        assert "iframe [frame=1" in snap.tree
        child_input = next(r for r, e in snap.refs.items() if e.frame_index == 1 and e.role == "textbox")
        child_btn = next(r for r, e in snap.refs.items() if e.frame_index == 1 and e.role == "button" and e.name == "Child Submit")
        assert child.evaluate("() => window.__muts") == 0
        shot = capture_annotated_screenshot(page, snap, tmp_path / "iframe-annotated.png")
        assert shot["refs_drawn"] >= 3
        assert child.evaluate("() => window.__muts") == 0
        resolve_ref(page, snap, child_input).fill("hello-frame")
        resolve_ref(page, snap, child_btn).click()
        assert child.locator("#child-in").input_value() == "hello-frame"
        assert child.locator("#child-out").text_content() == "frame-clicked"
    finally:
        page.close()
