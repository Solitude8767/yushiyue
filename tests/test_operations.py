"""真实 SQLite 持久化、任务边界和 Windows 生命周期。平台与更新均不联网。"""

import hashlib
import json
import os
import threading
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import data, done

from ysy import engine as engine_module
from ysy import updates
from ysy.desktop import Desktop, SingleInstance
from ysy.engine import Engine, make_jobs
from ysy.model import DEFAULT, SLOTS, Problem, now, plan
from ysy.provider import DemoProvider
from ysy.store import Store
from ysy.webapp import Host


def test_submit_idempotence(engine):
    req = data(request_id="a" * 32)
    a = engine.create(req)
    (j,) = done(engine, a)
    b = engine.create(req)
    assert b["reused"] and b["ids"] == [j["id"]]
    assert len(engine.store.jobs()) == 1
    with pytest.raises(Problem):
        engine.create(data(request_id="/invalid"))


def test_repeat_confirmation(engine):
    engine.make_client = lambda p, *args: DemoProvider({**p, "scenario": "normal"})
    req = data(mode="live", wxkey="DUMMYKEY", confirm_live=True, confirm_http=True)
    assert done(engine, engine.create(req))[0]["status"] == "success"
    with pytest.raises(Problem) as e:
        engine.create(req)
    assert e.value.code == 409
    assert done(engine, engine.create({**req, "confirm_repeat": True}))[0]["status"] == "success"


def test_missed_window(monkeypatch, engine):
    date = (now().date() + timedelta(days=2)).isoformat()
    monkeypatch.setattr(engine_module, "now", lambda: now() + timedelta(days=2))
    (j,) = done(engine, engine.create(data(date=date, instant=False)))
    assert j["status"] == "interrupted" and not j["attempts"]


def test_notification_and_close(db):
    notify = Mock()
    e = Engine(db, demo_timing=(0.01, 0.2), notify=notify)
    result = e.create(data(scenario="normal"))
    (j,) = done(e, result)
    assert j["status"] == "success" and notify.call_count == 1
    assert "演练" in notify.call_args[0][0]
    db.settings({**DEFAULT, "notify": False})
    b = e.create(data(instant=False, date=(now().date() + timedelta(days=2)).isoformat()))
    assert e.shutdown(2)
    assert db.get(b["ids"][0])["status"] == "stopped"
    assert notify.call_count == 1
    with pytest.raises(Problem):
        e.create(data())


def test_failed_notification_never_affects_outcome(db):
    e = Engine(db, notify=Mock(side_effect=RuntimeError("PRIVATE_DATA")), demo_timing=(0.01, 0.15))
    result = done(e, e.create(data()))
    assert result[0]["status"] == "success"
    assert "PRIVATE_DATA" not in json.dumps(db.logs())
    e.shutdown()


def test_legacy_import(api):
    saved = api.post("/api/templates", json=data(name="保留")).json
    val = {
        "version": 1,
        "advanced": {
            "by_hall": {h: {"selected_places": [2, 4], "priority": [4, 2, 2]} for h in ("A", "Y", "G")},
            "poll_interval_ms": 100,
            "request_timeout": 3.2,
            "max_wait_available_seconds": 10,
            "wxkey": "DONT_IMPORT",
        },
    }
    r = api.post("/api/import-v6", json=val)
    assert r.json["priorities"]["A"] == [4, 2]
    assert r.json["timeout"] == 4 and r.json["interval_ms"] == 100
    assert api.get("/api/state").json["templates"] == [saved]
    assert "DONT_IMPORT" not in api.get("/api/backup").text
    val["advanced"]["poll_interval_ms"] = -1
    assert api.post("/api/import-v6", json=val).status_code == 400
    assert api.get("/api/state").json["settings"] == r.json


def test_manual_recovery_from_disk(tmp_path):
    # Write the exact durable intent preceding a transport call, then reopen.
    store = Store(tmp_path)
    jobs = make_jobs(plan(data(order={SLOTS[0]: 2}), DEFAULT), "drive")
    j = jobs[0]
    j.update(
        status="submitting",
        success=[2],
        attempts=[
            {"court": 2, "result": "ok", "ts": j["created"]},
            {"court": 1, "result": "pending", "ts": j["created"]},
        ],
    )
    store.save(jobs)
    store.close()
    disk = Store(tmp_path)
    e = Engine(disk, make_client=Mock(side_effect=AssertionError("never replay")))
    try:
        r = disk.get(j["id"])
        assert r["status"] == "unknown" and r["success"] == [2]
        assert e.reconcile(j["id"], False)["status"] == "partial"
        assert not e.make_client.called
    finally:
        e.shutdown()
        disk.close()


def test_settings_persist_after_reopen(tmp_path):
    one = Store(tmp_path)
    t = one.save_template(data(name="周末双打"))
    one.settings({**DEFAULT, "theme": "dark", "default_template": t["id"]})
    one.close()
    two = Store(tmp_path)
    assert two.templates() == [t] and two.preferences()["theme"] == "dark"
    assert two.preferences()["default_template"] == t["id"]
    two.close()


def test_tray_loss_restore(db):
    desktop = Desktop(db)
    desktop.window = Mock()
    with pytest.raises(Problem):
        desktop.action("tray")
    desktop.window.hide.assert_not_called()
    desktop.icon = Mock(visible=True)
    desktop.tray_thread = Mock()
    desktop.tray_ok.set()
    desktop.action("tray")
    desktop.window.hide.assert_called_once()
    desktop._tray_failed()
    desktop.window.show.assert_called_once()
    desktop.window.restore.assert_called_once()
    assert not desktop.hidden
    assert desktop.shutdown()


def test_tray_ready_while_window_hide_throws(db):
    desktop = Desktop(db)
    desktop.icon = Mock(visible=True)
    desktop.tray_thread = Mock()
    desktop.tray_ok.set()
    desktop.window = Mock()
    desktop.window.hide.side_effect = OSError("synthetic")
    with pytest.raises(Problem):
        desktop.action("tray")
    desktop.window.show.assert_called_once()
    assert desktop.shutdown()


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_native_single_instance(tmp_path):
    notified = threading.Event()
    one = SingleInstance(tmp_path)
    try:
        assert one.first
        one.listen(notified.set)
        two = SingleInstance(tmp_path)
        try:
            assert not two.first and notified.wait(2)
        finally:
            two.close()
    finally:
        one.close()
    three = SingleInstance(tmp_path)
    try:
        assert three.first
    finally:
        three.close()


def test_host_unique_loopback(engine):
    one, two = Host(engine), Host(engine)
    try:
        assert one.origin.startswith("http://127.0.0.1:") and one.origin != two.origin
        assert one.secret != two.secret
        assert one.start().endswith("#" + one.secret)
    finally:
        one.close()
        two.close()


def test_reject_alien_origin_after_restart(api):
    assert api.get("/api/state", headers={"Origin": "https://unknown.invalid"}).status_code == 403
    assert api.post("/api/tasks", json={"data": "x" * 300000}).status_code == 413
    assert api.post("/api/tasks", content_type="application/json", data="broken").status_code == 400
    assert api.post("/api/window/tray", json={}).status_code == 409
    assert api.get("/").headers["X-Frame-Options"] == "DENY"


@pytest.mark.parametrize("mismatch", [True, False])
def test_stage_verified_update(tmp_path, monkeypatch, mismatch):
    sample = b"offline mock release"
    tag = "v7.3.1"
    obj = {
        "tag_name": tag,
        "assets": [
            {
                "id": 1,
                "size": len(sample),
                "name": "YuShiYue-v7.3.1-Windows-x64.zip",
                "digest": "sha256:" + hashlib.sha256(sample).hexdigest(),
            }
        ],
    }
    monkeypatch.setattr(updates.shutil, "which", lambda *_: "gh.exe")

    def run(argv, **kwargs):
        if argv[-1].endswith("/latest"):
            return SimpleNamespace(stdout=json.dumps(obj).encode())
        kwargs["stdout"].write(b"X" * len(sample) if mismatch else sample)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(updates.subprocess, "run", run)
    assert updates.latest()["newer"]
    if mismatch:
        with pytest.raises(Problem):
            updates.stage(tmp_path, tag)
        assert not list(tmp_path.rglob("*.zip"))
    else:
        target = updates.stage(tmp_path, tag)
        assert target["digest"] == obj["assets"][0]["digest"]
        assert target == updates.stage(tmp_path, tag)
    with pytest.raises(Problem):
        updates.stage(tmp_path, "v99.0.0")


def test_update_missing_cli(api, monkeypatch):
    monkeypatch.setattr(updates.shutil, "which", lambda *_: None)
    assert api.post("/api/updates", json={}).status_code == 422


def test_cursor_update_and_bad_allocations(engine, api):
    b = api.post("/api/tasks", json=data(order={SLOTS[0]: 1, SLOTS[1]: 1}, scenario="no_stock")).json
    assert api.post("/api/tasks/" + b["ids"][0] + "/stop", json={}).status_code == 200
    assert api.post("/api/batches/" + b["batch"] + "/stop", json={}).status_code == 200
    for j in done(engine, b):
        assert j["status"] == "stopped"
    assert "已停止" not in api.get("/api/history.csv?status=success").text
    assert "已停止" in api.get("/api/history.csv?today=true").text
    assert api.post("/api/tasks", json=data(order={SLOTS[0]: 9})).status_code == 400
