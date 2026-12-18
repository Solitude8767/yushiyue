import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
import requests
from conftest import data, done

from ysy.engine import Engine, make_jobs
from ysy.model import CN, DEFAULT, SLOTS, Problem, now, options, plan, selection, wxkey
from ysy.provider import LiveProvider, QueryError, parse_availability

S = SLOTS[-2]
OTHER = SLOTS[-1]


class Fake:
    def __init__(self, queue=None, answers=None):
        self.queue = queue or [{S: {2, 1}, OTHER: {1}}]
        self.answers = answers or ["ok"]
        self.gets = 0
        self.sent = []
        self.closed = False

    def query(self):
        result = self.queue[min(self.gets, len(self.queue) - 1)]
        self.gets += 1
        if callable(result):
            result = result()
        if isinstance(result, Exception):
            raise result
        return result

    def submit(self, s, c):
        result = self.answers[min(len(self.sent), len(self.answers) - 1)]
        self.sent.append((s, c))
        if callable(result):
            result = result()
        if isinstance(result, Exception):
            raise result
        return result

    def close(self):
        self.closed = True


def test_key():
    assert wxkey("  sample  ") == "sample"
    assert wxkey("https://26501.koksoft.com/page?wxkey=demo%2Bxyz&x=1") == "demo+xyz"
    for key in [
        None,
        "",
        "?wxkey=&a=1",
        "a b",
        "https://example.invalid/?wxkey=demo",
        "x&wxkey=1&wxkey=2",
    ]:
        with pytest.raises(Problem):
            wxkey(key)


def test_date():
    t = datetime(2026, 12, 31, 7, 59, 59, tzinfo=CN)
    cfg = plan(data(date="2027-01-01", instant=False), DEFAULT, t)
    assert cfg["runtime"] == "2026-12-31T08:00:00+08:00"
    with pytest.raises(Problem):
        plan(data(date="2027-01-01", instant=False), DEFAULT, t + timedelta(seconds=2))
    assert plan(data(date="2027-01-01"), DEFAULT, t)["runtime"].startswith("2026-12-31T07:59")
    assert selection(data(priority=[2, 2, 1]), DEFAULT)["priority"] == [2, 1]
    assert len(SLOTS) == 15 and len(DEFAULT["priorities"]) == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "live"},
        {"hall": "Z"},
        {"order": {}},
        {"order": {S: 3}},
        {"order": {S: 1.9}},
        {"order": {S: 0}},
        {"order": {S: True}},
        {"order": {"11-12": 1}},
        {"priority": [10]},
        {"priority": []},
        {"priority": [0]},
        {"date": "2001-01-01"},
        {"date": "not-date"},
        {"instant": 1},
        {"clock": "25:00"},
        {"mode": "LIVE"},
        {"policy": None},
        {"date": (now().date() + timedelta(days=2)).isoformat()},
    ],
)
def test_bad_input(kwargs):
    with pytest.raises(Problem):
        plan(data(**kwargs), DEFAULT)


def test_options():
    for h in ["timeout", "max_wait", "interval_ms"]:
        for value in [0, -1, float("inf"), float("nan"), True, "1", 60001]:
            with pytest.raises(Problem):
                options({**DEFAULT, h: value})


@pytest.mark.parametrize("first", [{OTHER: {1}}, {S: {3}}, {}])
def test_target_only(engine, first):
    client = Fake([first, {S: {2}}])
    engine.make_client = lambda *_: client
    (j,) = done(engine, engine.create(data()))
    assert j["success"] == [2] and j["status"] == "success"
    assert client.sent == [(S, 2)] and client.gets == 2 and client.closed


def test_dedup_courts_and_clear_rejection(engine):
    client = Fake(answers=["no", "ok"])
    engine.make_client = lambda *_: client
    (j,) = done(engine, engine.create(data(priority=[2, 2, 1])))
    assert j["success"] == [1]
    assert client.sent == [(S, 2), (S, 1)]


@pytest.mark.parametrize("result", ["unknown", requests.ReadTimeout("synthetic"), "false", None])
def test_uncertain_once_and_reconcile(engine, result):
    client = Fake(answers=[result, "ok"])
    engine.make_client = lambda *_: client
    (j,) = done(engine, engine.create(data()))
    assert client.sent == [(S, 2)] and j["status"] == "unknown"
    with pytest.raises(Problem):
        engine.create(data())
    j = engine.reconcile(j["id"], True)
    assert j["status"] == "success" and j["success"] == [2]
    with pytest.raises(Problem):
        engine.reconcile(j["id"], True)


def test_enough_policy(engine):
    fake = Fake([{S: {1}}, {S: {1, 2}}])
    engine.make_client = lambda *_: fake
    (j,) = done(engine, engine.create(data(policy="enough", order={S: 2})))
    assert fake.gets == 2 and j["success"] == [2, 1]


def test_split_and_one_query(engine):
    f = Fake()
    engine.make_client = lambda *_: f
    a, b = done(engine, engine.create(data(order={S: 1, OTHER: 1})))
    assert f.gets == 1 and a["batch"] == b["batch"] and a["id"] != b["id"]
    assert a["success"] == [2] and b["success"] == [1]
    assert a["slot"] == S and b["slot"] == OTHER


@pytest.mark.parametrize(
    ("scene", "status"),
    [
        ("normal", "success"),
        ("no_stock", "empty"),
        ("flaky", "success"),
        ("invalid", "failed"),
        ("reject", "failed"),
        ("delayed", "success"),
        ("partial", "partial"),
        ("unknown", "unknown"),
    ],
)
def test_all_scenarios(engine, scene, status):
    (j,) = done(engine, engine.create(data(scenario=scene, order={S: 2})))
    assert j["status"] == status
    if status == "partial":
        assert j["success"] == [2]


def test_stop_query_in_progress(engine):
    gate = threading.Event()
    entered = threading.Event()

    def query():
        entered.set()
        gate.wait(2)
        return {S: {1}, OTHER: {2}}

    fake = Fake([query])
    engine.make_client = lambda *_: fake
    b = engine.create(data(order={S: 1, OTHER: 1}))
    assert entered.wait(1)
    engine.stop(b["ids"][0])
    assert engine.store.get(b["ids"][0])["status"] == "stopping"
    gate.set()
    stopped, other = done(engine, b)
    assert stopped["status"] == "stopped" and other["status"] == "success"
    assert fake.sent == [(OTHER, 2)]


@pytest.mark.parametrize(
    "answer,expected", [("ok", "success"), ("no", "stopped"), ("unknown", "unknown")]
)
def test_stop_while_submitting(engine, answer, expected):
    gate = threading.Event()
    entered = threading.Event()

    def post():
        entered.set()
        gate.wait(2)
        return answer

    f = Fake(answers=[post])
    engine.make_client = lambda *_: f
    b = engine.create(data())
    assert entered.wait(1)
    j = engine.store.get(b["ids"][0])
    assert j["attempts"][-1]["result"] == "pending" and j["status"] == "submitting"
    engine.stop(b["batch"], True)
    gate.set()
    (j,) = done(engine, b)
    assert j["status"] == expected and len(f.sent) == 1


def test_concurrent_duplicate(engine):
    task = data(date=(now().date() + timedelta(days=2)).isoformat(), instant=False)

    def create(_):
        try:
            return engine.create(task)
        except Problem as ex:
            assert ex.code == 409

    with ThreadPoolExecutor(8) as workers:
        results = [v for v in workers.map(create, range(8)) if v]
    assert len(results) == 1
    engine.stop(results[0]["batch"], True)
    assert done(engine, results[0])[0]["status"] == "stopped"


def test_stale_after_restart(db):
    j, k = make_jobs(plan(data(order={S: 1, OTHER: 1}), DEFAULT), "unit")
    j["status"] = "submitting"
    j["attempts"].append({"court": 1, "result": "pending", "ts": j["created"]})
    db.save([j, k])
    e = Engine(db)
    assert db.get(j["id"])["status"] == "unknown"
    assert db.get(k["id"])["status"] == "interrupted"
    assert db.clear_history("demo") == 1 and len(db.jobs()) == 1
    assert e.reconcile(j["id"], False)["status"] == "failed"
    assert e.shutdown()


def test_credentials_not_persisted_on_error(engine):
    marker = "NEVER_PERSIST_IN_DB"
    f = Fake([requests.ConnectionError(marker)])
    engine.make_client = lambda *_: f
    (j,) = done(
        engine, engine.create(data(mode="live", wxkey=marker, confirm_live=True, confirm_http=True))
    )
    assert j["status"] == "failed"
    assert marker not in json.dumps([engine.store.jobs(), engine.store.logs(), engine.store.backup()])
    for path in engine.store.root.glob("*sqlite3*"):
        assert marker.encode() not in path.read_bytes()


def test_live_cache_same_account(engine):
    gate = threading.Event()
    started = threading.Event()

    def query():
        started.set()
        gate.wait(2)
        return {S: {1}, OTHER: {1}}

    f = Fake([query])
    engine.make_client = lambda *_: f
    req = data(mode="live", wxkey="UNIT", confirm_live=True, confirm_http=True)
    a = engine.create(req)
    assert started.wait(1)
    b = engine.create({**req, "order": {OTHER: 1}})
    gate.set()
    assert done(engine, a)[0]["status"] == "success"
    assert done(engine, b)[0]["status"] == "success"
    assert f.gets == 1


def test_parse():
    assert parse_availability(
        [
            True,
            json.dumps({"rows": [{"timemc": "08:00", "endtimemc": "08:30:00", "c1": "i", "c9": "i"}]}),
        ]
    ) == {SLOTS[0]: {1}}
    for bad in [
        {},
        [False, {}],
        ["true", {}],
        [True, "bad"],
        [True, {"rows": [{}]}],
        [True, {"rows": None}],
    ]:
        with pytest.raises(QueryError):
            parse_availability(bad)


class Reply:
    def __init__(self, payload, status=200):
        self.value = payload
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def json(self):
        return self.value


def test_provider(monkeypatch):
    c = LiveProvider(data(), "demo+xyz", DEFAULT)
    for value, expect in [
        ([True], "ok"),
        ([False], "no"),
        (["false"], "unknown"),
        ([1], "unknown"),
        (None, "unknown"),
    ]:

        def post(url, **kw):
            assert url == "http://26501.koksoft.com/HomefuntionV2json.aspx" and not kw["allow_redirects"]
            assert kw["data"]["wxkey"] == "demo+xyz"
            assert json.loads(kw["data"]["searchparam"])["cdstring"] == "A:1,19:00-20:00;"
            assert "wxkey" not in kw["headers"]["Referer"]
            return Reply(value)

        monkeypatch.setattr(c.session, "post", post)
        assert c.submit(S, 1) == expect
    monkeypatch.setattr(c.session, "post", lambda *_a, **_kw: Reply([True], 302))
    assert c.submit(S, 1) == "unknown"
    monkeypatch.setattr(c.session, "get", lambda *_a, **_kw: Reply([True, {"rows": []}]))
    assert c.query() == {}
    for status in [302, 403, 429, 503]:
        monkeypatch.setattr(c.session, "get", lambda *_a, **_kw: Reply(None, status))
        with pytest.raises(QueryError) as info:
            c.query()
        assert info.value.retry is (status == 503)
    c.close()
    assert c.key == ""
