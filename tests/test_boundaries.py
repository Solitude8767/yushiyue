"""跨休眠边界、批次中部分成功和历史清理的回归。"""

import threading
from datetime import timedelta

import pytest
from conftest import data, done

from ysy import engine as engine_module
from ysy import store as store_module
from ysy.model import SLOTS, Problem, now, wxkey
from ysy.provider import DemoProvider


@pytest.mark.parametrize("query", ["", "?orderdate=2027-01-31", "?lxbh=Y", "?key=test#tail"])
def test_require_key_in_full_url(query):
    with pytest.raises(Problem):
        wxkey("https://26501.koksoft.com/weixinordernewv7.aspx" + query)


def test_keep_future_live_receipt_during_cleanup(api, engine, monkeypatch):
    engine.make_client = lambda p, *a: DemoProvider({**p, "scenario": "normal"})
    req = data(mode="live", wxkey="SYNTHETIC", confirm_live=True)
    (j,) = done(engine, engine.create(req))
    assert j["status"] == "success"
    for elapsed in (0, 1):
        current = now() + timedelta(days=elapsed)
        monkeypatch.setattr(store_module, "now", lambda: current)
        assert api.post("/api/history/clear", json={"mode": "live"}).json["count"] == 0
        assert api.post("/api/tasks", json=req).status_code == 409
        assert engine.store.get(j["id"])["success"] == [2]
    monkeypatch.setattr(store_module, "now", lambda: now() + timedelta(days=2))
    assert api.post("/api/history/clear", json={"mode": "live"}).json["count"] == 1
    assert not engine.store.jobs()


@pytest.mark.parametrize("when", ["query", "first_post"])
def test_resume_after_expiry_between_operations(engine, monkeypatch, when):
    # Simulate a system clock jump with no corresponding monotonic advance.
    sent = []
    current = now()
    monkeypatch.setattr(engine_module, "now", lambda: current)

    class Paused(DemoProvider):
        def query(self):
            nonlocal current
            if when == "query":
                current += timedelta(minutes=10)
            return super().query()

        def submit(self, slot, court):
            nonlocal current
            sent.append((slot, court))
            current += timedelta(minutes=10)
            return "ok"

    engine.make_client = Paused
    first, second = SLOTS[-2:]
    a, b = done(engine, engine.create(data(order={first: 2, second: 1})))
    assert b["status"] == "interrupted" and not b["attempts"]
    if when == "query":
        assert a["status"] == "interrupted" and not sent
    else:
        assert a["status"] == "partial" and a["success"] == [2]
        assert sent == [(first, 2)]


def test_query_rounds_visible_while_running(engine):
    ready, proceed = threading.Event(), threading.Event()

    class Paused(DemoProvider):
        def query(self):
            if self.queries == 1:
                ready.set()
                assert proceed.wait(3)
            self.queries += 1
            return {} if self.queries == 1 else {SLOTS[-2]: {2}}

    engine.demo_timing = (0.03, 3)
    engine.make_client = Paused
    run = engine.create(data())
    try:
        assert ready.wait(2)
        j = engine.store.get(run["ids"][0])
        assert j["status"] == "querying" and j["queries"] == 2
        assert len(engine.store.logs(job=j["id"])) == 2
    finally:
        proceed.set()
    assert done(engine, run)[0]["status"] == "success"
