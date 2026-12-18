"""Protocol boundary and abnormal-exit tests. Never talk to the venue."""

import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from conftest import data, done

from ysy.engine import Engine
from ysy.model import SLOTS
from ysy.store import Store


@pytest.mark.parametrize("lost", [False, True])
def test_prepared_requests_and_receipt_loss(api, engine, monkeypatch, lost):
    key = "SYNTHETIC+VALUE/="
    calls = []

    def send(_, req, **kw):
        calls.append(req.method)
        url = urlsplit(req.url)
        assert url.scheme == "http" and kw["allow_redirects"] is False
        assert kw.get("verify") is not False
        assert url.hostname == "26501.koksoft.com"
        assert not kw.get("proxies")
        assert "no-store" in req.headers["Cache-Control"]
        r = requests.Response()
        r.status_code = 200
        r._content_consumed = True
        if req.method == "GET":
            assert parse_qs(url.query)["wxkey"] == [key]
            data = [
                True,
                json.dumps({"rows": [{"timemc": "19:00", "endtimemc": "20:00", "c2": "i", "c1": "i"}]}),
            ]
        elif req.method == "POST":
            assert req.headers["Origin"] == "http://26501.koksoft.com"
            assert req.headers["Referer"].startswith("http://26501.koksoft.com/weixinordernewv7.aspx?")
            assert key not in req.headers["Referer"] and "wxkey" not in req.headers["Referer"]
            form = parse_qs(req.body)
            assert form["wxkey"] == [key]
            assert json.loads(form["searchparam"][0])["cdstring"] == "A:2,19:00-20:00;"
            if lost:
                raise requests.ReadTimeout("discard " + key)
            data = [True, {"account": "NOT_BE_SAVED", "other": key}]
        else:
            pytest.fail("unexpected method")
        r._content = json.dumps(data).encode()
        return r

    monkeypatch.setattr(requests.sessions.Session, "request", ORIGINAL_REQUEST)
    monkeypatch.setattr(requests.sessions.Session, "send", send)
    cfg = data(
        mode="live",
        confirm_live=True,
        confirm_http=True,
        wxkey="https://26501.koksoft.com/?wxkey=SYNTHETIC%2BVALUE%2F%3D",
    )
    assert api.post("/api/check", json=cfg).status_code == 200
    (j,) = done(engine, api.post("/api/tasks", json=cfg).json)
    assert calls == ["GET", "GET", "POST"]
    assert j["status"] == ("unknown" if lost else "success")
    for url in ["state", "backup", "history.csv", "logs.csv", "logs"]:
        raw = api.get("/api/" + url).text
        assert "NOT_BE_SAVED" not in raw and "SYNTHETIC" not in raw


# Save the high-level request implementation before the autouse fixture replaces it.
# The transport entry point is always intercepted, including check-key calls.
ORIGINAL_REQUEST = requests.sessions.Session.request


def test_abrupt_exit_after_pending_intent(tmp_path):
    script = """
import os,sys,time
from datetime import timedelta
from ysy.store import Store
from ysy.engine import Engine
from ysy.model import SLOTS,now
class Fake:
    def query(self):return {SLOTS[0]:{1,2}}
    def submit(self,*args):os._exit(29)
    def close(self):pass
db=Store(sys.argv[1])
e=Engine(db,make_client=lambda *_:Fake(),demo_timing=(0.01,1))
e.create(dict(hall='A',mode='demo',order={SLOTS[0]:1},instant=True,date=(now().date()+timedelta(days=1)).isoformat()))
time.sleep(3)
"""
    child = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        timeout=10,
    )
    assert child.returncode == 29
    s = Store(tmp_path)
    try:
        assert s.jobs()[0]["attempts"][0]["result"] == "pending"
        e = Engine(s, make_client=lambda *_: pytest.fail("Never replay a lost receipt"))
        assert s.jobs()[0]["status"] == "unknown"
        assert len(s.jobs()[0]["attempts"]) == 1
        e.shutdown()
    finally:
        s.close()


def test_max_slots_three_venues(db):
    e = Engine(db, demo_timing=(0.025, 6.0))
    runs = [e.create(data(hall=h, order={s: 2 for s in SLOTS}, priority=[5, 4])) for h in "AYG"]
    groups = [done(e, r) for r in runs]
    assert len(db.jobs()) == 45 and all(len(g) == 15 for g in groups)
    assert all(j["success"] == [5, 4] and j["queries"] == 1 for j in db.jobs())
    assert e.shutdown()
