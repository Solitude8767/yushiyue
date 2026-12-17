import socket
import time
from datetime import timedelta

import pytest
import requests

from ysy.engine import Engine
from ysy.model import SLOTS, now
from ysy.store import Store
from ysy.webapp import make_app


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def no(*a, **kw):
        pytest.fail("真实网络不应在测试中被访问")

    monkeypatch.setattr(requests.sessions.Session, "request", no)
    monkeypatch.setattr(socket.socket, "connect", no)


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path)
    yield store
    store.close()


@pytest.fixture
def engine(db):
    inst = Engine(db, demo_timing=(0.015, 0.17))
    yield inst
    assert inst.shutdown()


def data(**kwargs):
    return {
        "mode": "demo",
        "date": (now().date() + timedelta(days=1)).isoformat(),
        "instant": True,
        "hall": "A",
        "order": {SLOTS[-2]: 1},
        "priority": [2, 1],
        **kwargs,
    }


def done(engine, request):
    start = time.monotonic()
    while time.monotonic() - start < 4:
        with engine.lock:
            if request["batch"] not in engine.batches:
                return [engine.store.get(i) for i in request["ids"]]
        time.sleep(0.01)
    pytest.fail("任务未按时结束")


@pytest.fixture
def api(engine):
    app = make_app(engine, "client", lambda: "http://localhost")
    c = app.test_client()
    c.environ_base["HTTP_X_YU_SESSION"] = "client"
    return c
