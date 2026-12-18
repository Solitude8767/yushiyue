from conftest import data, done

from ysy.model import DEFAULT, SLOTS
from ysy.provider import DemoProvider


def test_gate(api):
    meta = api.get("/api/meta").json
    assert meta["version"] == "7.2.0" and meta["venue_scheme"] == "http"
    assert api.get("/api/state", headers={"X-Yu-Session": "bad"}).status_code == 403
    assert (
        api.post("/api/tasks", json=data(), headers={"Origin": "https://example.invalid"}).status_code
        == 403
    )
    assert api.post("/api/tasks", data="{}").status_code == 415
    assert api.post("/api/tasks", json=[]).status_code == 400
    assert api.get("/api/state", headers={"Host": "other"}).status_code == 403
    assert api.get("/api/state").headers["Cache-Control"] == "no-store"
    assert api.get("/ui/other.py").status_code == 404


def test_full_flow(api, engine):
    before = api.get("/api/state").json
    assert "jobs" not in api.get("/api/state?revision=" + str(before["revision"])).json
    reply = api.post("/api/tasks", json=data(scenario="unknown", wxkey="never"))
    assert reply.status_code == 201
    (j,) = done(engine, reply.json)
    assert j["status"] == "unknown"
    assert api.post("/api/history/clear", json={"mode": "demo"}).json["count"] == 0
    assert (
        api.post(f"/api/tasks/{j['id']}/resolve", json={"confirmed": True}).json["status"] == "success"
    )
    assert "预约成功" in api.get("/api/history.csv?mode=demo").text
    assert "预约成功" not in api.get("/api/history.csv?mode=live").text
    assert "never" not in api.get("/api/state").text
    assert api.post("/api/history/clear", json={"mode": "demo"}).json["count"] == 1
    assert api.get("/api/state").json["jobs"] == []


def test_backup(api):
    res = api.post("/api/templates", json=data(name="周末", wxkey="never")).json
    assert res["name"] == "周末" and "wxkey" not in res
    key = res["id"]
    assert api.post("/api/templates", json=data(name="周末")).status_code == 400
    assert api.post("/api/settings", json={**DEFAULT, "default_template": key}).status_code == 200
    backup = api.get("/api/backup").json
    assert "never" not in str(backup)
    assert api.post("/api/templates/" + key + "/delete", json={}).status_code == 200
    assert not api.get("/api/state").json["settings"]["default_template"]
    assert api.post("/api/restore", json=backup).status_code == 200
    assert api.get("/api/state").json["templates"][0]["id"] == key
    assert api.post("/api/restore", json={**backup, "templates": []}).status_code == 400
    assert api.get("/api/backup").json == backup


def test_log(api, db):
    db.log("test-unique")
    db.log("order-event", "job")
    a = api.get("/api/logs?job=job").json["items"]
    assert len(a) == 1
    assert "test-unique" in api.get("/api/logs.csv").text
    assert api.get("/api/logs?after=oops").status_code == 400
    api.post("/api/logs/clear", json={})
    assert "test-unique" not in api.get("/api/logs.csv").text
    assert "order-event" not in api.get("/api/logs.csv").text
    assert len(api.get(f"/api/logs?after={a[0]['seq']}").json["items"]) == 1


def test_check_without_selecting_slots(api, engine):
    engine.make_client = lambda *_: DemoProvider(
        {"scenario": "normal", "priority": [1], "order": {SLOTS[0]: 1}}
    )
    assert (
        api.post(
            "/api/check", json={"hall": "A", "wxkey": "unit", "confirm_live": True, "confirm_http": True}
        ).status_code
        == 200
    )
    assert api.post("/api/check", json={"hall": "A", "wxkey": "unit"}).status_code == 400
    assert api.get("/api/state").json["jobs"] == []
