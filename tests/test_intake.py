"""User-directed single-copy handoff; no real clipboard, network, session or orders."""

import json
import threading
import time
from datetime import timedelta

import pytest
import requests
from conftest import data, done

from ysy import intake
from ysy.clipboard import ClipboardBusy
from ysy.intake import LinkInbox
from ysy.model import HOST, SLOTS, Problem, now, venue_link, wxkey
from ysy.provider import QueryError
from ysy.webapp import make_app

BASE = f"https://{HOST}/weixinordernewv7.aspx"
SAMPLE = "SAMPLE_ONLY+VALUE/="
NORMAL = BASE + "?lxbh=A&orderdate=2027-1-3&wxkey=SAMPLE_ONLY%2BVALUE%2F%3D#wechat_redirect"
PASTE = dict(action="paste", confirm_import=True, link=NORMAL)
NEXT = dict(action="next", confirm_import=True)
CURRENT = dict(action="current", confirm_import=True)


class TestCopy:
    """Only count explicit reads, never call an OS clipboard function."""

    number = 1
    text = NORMAL
    reads = 0
    seen = 0
    busy = 0

    def copy(self, text):
        self.text = text
        self.number += 1

    def sequence(self):
        self.seen += 1
        return self.number

    def receive(self, version):
        if self.busy:
            self.busy -= 1
            raise ClipboardBusy()
        assert self.number == version
        self.reads += 1
        return venue_link(self.text)


@pytest.fixture
def box():
    desk = LinkInbox(TestCopy(), wait=1.5, interval=0.01)
    yield desk
    desk.close()


@pytest.fixture
def client(engine, box):
    c = make_app(engine, "unit", lambda: "http://localhost", inbox=box).test_client()
    c.environ_base["HTTP_X_YU_SESSION"] = "unit"
    return c


def until(box, ticket, state):
    timeout = time.monotonic() + 1
    while time.monotonic() < timeout:
        result = box.status(ticket)
        if result["state"] == state:
            return result
        time.sleep(0.01)
    pytest.fail(f"never entered {state}")


@pytest.mark.parametrize(
    "link",
    [
        NORMAL,
        NORMAL.replace("%2B", "+"),
        NORMAL.replace("%2B", "+").replace("%2F%3D", "/="),
        NORMAL.replace("https://", "HTTP://"),
        NORMAL.replace("wxkey=", "WxKey="),
        NORMAL.replace("wxkey=", "%77xkey="),
        NORMAL.replace("&", "&amp;"),
        NORMAL.replace(HOST, HOST + ":443"),
        "\ufeff" + NORMAL + "\r\n",
        NORMAL.replace("https://", "http://").replace(HOST, HOST + ":80"),
    ],
)
def test_exact_decoding_and_metadata(link):
    x = venue_link(link)
    assert x.key == SAMPLE == wxkey(link) and "SAMPLE" not in repr(x)
    assert x.hall == "A" and x.day == "2027-01-03" and x.order_page


def test_can_stop_earlier_when_the_link_itself_has_the_field():
    x = venue_link(f"http://{HOST}/intro?wxkey=EXAMPLE%252B")
    assert x.key == "EXAMPLE%2B" and x.day == "" and not x.order_page
    assert wxkey("  secret+with/slash==  ") == "secret+with/slash=="
    assert wxkey("wxkey=DEMO%2Babc&test=2") == "DEMO+abc"
    x = venue_link(BASE + "?lxbh=Z&orderdate=2027-02-31&wxkey=sample")
    assert not x.hall and not x.day


@pytest.mark.parametrize(
    "raw",
    [
        "",
        None,
        {},
        "SAMPLE_ONLY",
        "wxkey=abc",
        f"javascript://{HOST}/?wxkey=abc",
        f"https://{HOST}.invalid/x?wxkey=abc",
        f"https://{HOST}@example.invalid/intro?wxkey=abc",
        f"https://user@{HOST}/?wxkey=abc",
        f"https://{HOST}:8443/intro?wxkey=abc",
        f"https://{HOST}:80/intro?wxkey=abc",
        "https://[bad-host?wxkey=a",
        f"https://{HOST}\\@other/intro?wxkey=abc",
        f"请复制 https://{HOST}/?wxkey=abc",
        BASE + "?wxkey=",
        BASE + "?wxkey=a&wxkey=b",
        BASE + "?WxKeY=b&%77xkey=a",
        BASE + "?wxkey=a&WXKEY=",
        BASE + "?lxbh=A",
        BASE + "?wxkey=%EA",
        BASE + "?wxkey=a%2",
        BASE + "?wxkey=a%20b",
        BASE + "?wxkey=abc%0a",
        BASE + "?wxkey=hi#?wxkey=other",
        BASE + "?return_url=https%3A%2F%2Fexample.invalid%2F%3Fwxkey%3Dabc",
        BASE + "?wxkey=x&url=https://example.invalid",
        BASE + "?wxkey=" + "x" * 2049,
        BASE + "?foo=" + "X" * 9000,
        BASE + "?wxkey=z" + "&x=b" * 81,
        BASE + "?wxkey=abc\nnot_allowed",
        BASE + "?wxkey=abc;wxkey=b",
    ],
)
def test_no_guessing_secrets(raw):
    with pytest.raises(Problem) as error:
        venue_link(raw)
    assert HOST not in str(error.value) and "SAMPLE" not in str(error.value)


def test_handoff_only_after_explicit_request(box, client):
    for path in ["meta", "state", "backup", "logs", "history.csv"]:
        assert client.get("/api/" + path).status_code == 200
    assert client.post("/api/links/open", json={"action": "next"}).status_code == 400
    assert (
        client.post(
            "/api/links/open", json=NEXT, headers={"Origin": "https://example.invalid"}
        ).status_code
        == 403
    )
    assert client.get("/api/links/open").status_code == 405
    assert box.source.seen == box.source.reads == 0
    started = client.post("/api/links/open", json=NEXT).json
    time.sleep(0.05)
    assert started["state"] == "waiting" and box.source.reads == 0 and box.source.seen > 0
    assert client.post("/api/links/open", json=NEXT).status_code == 409
    box.source.copy(NORMAL)
    summary = until(box, started["ticket"], "ready")
    assert summary["hall"] == "A" and not summary["verified"]
    assert "SAMPLE" not in json.dumps(summary)
    assert box.link.key == SAMPLE
    box.thread.join(1)
    before = box.source.seen
    box.source.copy(NORMAL.replace("SAMPLE", "ANOTHER"))
    time.sleep(0.03)
    assert box.source.reads == 1 and box.link.key == SAMPLE and box.source.seen == before
    assert client.post("/api/links/status", json={"ticket": "BAD"}).status_code == 410
    assert client.post("/api/links/forget", json={"ticket": started["ticket"]}).status_code == 200
    assert not box.link and not box.ticket


def test_unrelated_copy_ends_wait(box):
    token = box.begin(NEXT)["ticket"]
    box.source.copy("other private data")
    r = until(box, token, "error")
    assert "private data" not in r["reason"] and not box.link
    box.source.copy(NORMAL)
    box.thread.join(1)
    assert box.source.reads == 1 and not box.link


def test_watcher_does_not_propagate_native_errors(box, monkeypatch):
    def fail(_):
        raise RuntimeError("DONT_ECHO_SECRET")

    monkeypatch.setattr(box.source, "receive", fail)
    token = box.begin(NEXT)["ticket"]
    box.source.copy("something")
    r = until(box, token, "error")
    assert "DONT_ECHO" not in json.dumps(r)


@pytest.mark.parametrize("expire_at", ["counter", "busy"])
def test_resume_during_receive_does_not_open_clipboard_after_expiry(box, monkeypatch, expire_at):
    # Windows can suspend between the sequence-number probe and opening the clipboard,
    # or while waiting for an app to finish copying. Never read an expired transfer.
    class Sleepy(TestCopy):
        def sequence(self):
            number = super().sequence()
            if self.seen > 1:
                if expire_at == "counter":
                    box.deadline = 0
                return number + 1
            return number

        def receive(self, version):
            self.reads += 1
            if expire_at == "busy" and self.reads == 1:
                box.deadline = 0
                raise ClipboardBusy()
            return venue_link(NORMAL)

    monkeypatch.setattr(box, "source", Sleepy())
    box.begin(NEXT)
    box.thread.join(1)
    assert not box.thread.is_alive()
    assert box.source.reads == (0 if expire_at == "counter" else 1)
    assert not box.link and not box.ticket


def test_current_once_and_busy_retry(box):
    box.source.busy = 2
    reply = box.begin(CURRENT)
    assert box.source.reads == 1 and box.link.key == SAMPLE
    box.forget(reply["ticket"])
    box.source.busy = 9
    with pytest.raises(Problem) as err:
        box.begin(CURRENT)
    assert err.value.code == 409 and not box.link


def test_cancel_and_timeout():
    board = TestCopy()
    desk = LinkInbox(board, wait=0.09, life=0.13, interval=0.01)
    try:
        token = desk.begin(NEXT)["ticket"]
        desk.forget(token)
        board.copy(NORMAL)
        desk.thread.join(1)
        assert board.reads == 0
        token = desk.begin(NEXT)["ticket"]
        desk.thread.join(1)
        assert board.reads == 0 and not desk.ticket
        with pytest.raises(Problem):
            desk.status(token)
        token = desk.begin(CURRENT)["ticket"]
        desk.timer.join(1)
        assert not desk.link and not desk.ticket
        with pytest.raises(Problem):
            desk.status(token)
    finally:
        desk.close()
    with pytest.raises(Problem):
        desk.begin(NEXT)


def test_no_access_outside_native_window(api):
    assert not api.get("/api/meta").json["receive_link"]
    assert api.post("/api/links/open", json=NEXT).status_code == 409
    assert api.post("/api/links/open", json=CURRENT).status_code == 409


def test_link_reads_only_with_consent_and_only_checks_target(client, engine, box):
    operations = []

    class Provider:
        def __init__(self, cfg, key, settings):
            assert key == SAMPLE
            assert cfg["hall"] == "A"
            assert cfg["date"] == (now().date() + timedelta(days=1)).isoformat()

        def query(self):
            operations.append("get")
            return {SLOTS[-2]: set()}

        def submit(self, *_):
            pytest.fail("no order in read-only flow")

        def close(self):
            operations.append("closed")

    engine.make_client = Provider
    resp = client.post("/api/links/open", json=PASTE)
    ticket = resp.json["ticket"]
    assert "SAMPLE" not in resp.text and resp.json["state"] == "ready"
    body = {"link_ticket": ticket, "hall": "A"}
    assert client.post("/api/check", json=body).status_code == 400
    assert client.post("/api/links/reuse", json={"ticket": ticket, "keep": True}).status_code == 409
    body["confirm_live"] = True
    assert client.post("/api/check", json=body).status_code == 400
    assert client.post("/api/tasks", json=data(mode="live", **body)).status_code == 400
    assert box.state == "ready" and not operations
    body["confirm_http"] = True
    assert client.post("/api/check", json={**body, "wxkey": "another"}).status_code == 400
    assert client.post("/api/tasks", json=data(mode="live", **body)).status_code == 409
    assert not operations
    result = client.post("/api/check", json=body)
    assert result.status_code == 200 and "SAMPLE" not in result.text
    assert result.json["intake"]["verified"]["slots"] == 1 and operations == ["get", "closed"]
    assert not engine.store.jobs()
    assert client.post("/api/tasks", json=data(mode="live", **{**body, "hall": "Y"})).status_code == 409
    assert (
        client.post("/api/tasks", json=data(mode="live", **{**body, "confirm_live": False})).status_code
        == 400
    )
    assert not engine.store.jobs()


@pytest.mark.parametrize("keep", [True, False])
def test_task_uses_checked_value_never_stores_key_or_ticket(keep, client, engine, box):
    events = []

    class Provider:
        def __init__(self, cfg, key, settings):
            assert key == SAMPLE

        def query(self):
            events.append("q")
            return {SLOTS[-2]: {2}}

        def submit(self, slot, court):
            events.append((slot, court))
            return "ok"

        def close(self):
            pass

    engine.make_client = Provider
    s = client.post("/api/links/open", json=CURRENT).json
    ticket = s["ticket"]
    params = dict(hall="A", link_ticket=ticket, confirm_live=True, confirm_http=True)
    assert client.post("/api/check", json=params).status_code == 200
    assert client.post("/api/links/reuse", json={"ticket": ticket, "keep": keep}).json["keep"] is keep
    result = client.post("/api/tasks", json=data(mode="live", **params))
    assert result.status_code == 201
    (j,) = done(engine, result.json)
    assert j["status"] == "success" and events == ["q", "q", (SLOTS[-2], 2)]
    assert bool(box.link) == keep
    for name in ["state", "backup", "history.csv", "logs.csv", "logs", "meta"]:
        out = client.get("/api/" + name).text
        assert "SAMPLE" not in out and ticket not in out and "link_ticket" not in out
    for file in engine.store.root.glob("yushiyue.sqlite3*"):
        content = file.read_bytes()
        assert b"SAMPLE" not in content and ticket.encode() not in content


@pytest.mark.parametrize("problem", ["empty", "denied", "network", "unexpected"])
def test_failed_check_cannot_enable_booking(problem, client, engine, box):
    class Provider:
        def query(self):
            if problem == "empty":
                return {}
            if problem == "denied":
                raise QueryError("平台拒绝查询。")
            if problem == "network":
                raise QueryError("temporarily unavailable", True)
            raise requests.ConnectionError("SAMPLE_ONLY_PRIVATE")

        def close(self):
            pass

    engine.make_client = lambda *_: Provider()
    ticket = client.post("/api/links/open", json=PASTE).json["ticket"]
    params = dict(link_ticket=ticket, confirm_live=True, confirm_http=True, hall="A")
    response = client.post("/api/check", json=params)
    assert response.status_code == (500 if problem == "unexpected" else 422)
    assert "SAMPLE" not in response.text and "SAMPLE" not in client.get("/api/logs.csv").text
    assert not box.review and not box.keep and box.state == "ready"
    assert client.post("/api/tasks", json=data(mode="live", **params)).status_code == 409


def test_cancel_verification_and_reconnect_are_isolated(box):
    in_flight = threading.Event()
    release = threading.Event()
    results = []
    ticket = box.begin(PASTE)["ticket"]

    def check_once(payload):
        in_flight.set()
        assert release.wait(2)
        return {"date": intake.tomorrow(), "hall": "A", "slots": 8, "message": "ok"}

    def worker():
        try:
            box.verify(ticket, {"hall": "A", "confirm_live": True, "confirm_http": True}, check_once)
        except Problem as exc:
            results.append(exc.code)

    th = threading.Thread(target=worker)
    th.start()
    try:
        assert in_flight.wait(1)
        with pytest.raises(Problem):
            box.verify(ticket, {"hall": "A", "confirm_live": True, "confirm_http": True}, check_once)
        box.forget(ticket)
        other = box.begin({**PASTE, "link": NORMAL.replace("SAMPLE", "SECOND")})
    finally:
        release.set()
        th.join(2)
    assert results == [410] and not box.review and box.link.key.startswith("SECOND")
    assert box.status(other["ticket"])["state"] == "ready"


def test_rollover_invalidates_check(box, monkeypatch):
    token = box.begin(PASTE)["ticket"]
    box.verify(
        token,
        {"confirm_live": True, "confirm_http": True, "hall": "A"},
        lambda *_: dict(hall="A", date=intake.tomorrow(), slots=15, message="ok"),
    )
    monkeypatch.setattr(intake, "tomorrow", lambda: "2099-01-01")
    assert box.status(token)["state"] == "ready" and not box.review
    with pytest.raises(Problem):
        box.book(
            token,
            {"confirm_live": True, "confirm_http": True, "hall": "A", "mode": "live"},
            lambda _: pytest.fail("expired"),
        )


def test_explicit_reset_forgets_old_view_and_can_rearm(client, box):
    first = client.post("/api/links/open", json=CURRENT).json
    assert (
        client.post(
            "/api/links/forget", json={"reset": True}, headers={"X-Yu-Session": "other"}
        ).status_code
        == 403
    )
    assert box.link
    assert client.post("/api/links/forget", json={"reset": True}).status_code == 200
    assert not box.link
    second = client.post("/api/links/open", json=NEXT).json
    client.post("/api/links/forget", json={"ticket": first["ticket"]})
    assert box.status(second["ticket"])["state"] == "waiting"
    assert box.source.reads == 1


def test_hard_expiry_after_sleep(box):
    r = box.begin(PASTE)
    box.deadline = 0
    with pytest.raises(Problem):
        box.status(r["ticket"])
    assert box.link is None
