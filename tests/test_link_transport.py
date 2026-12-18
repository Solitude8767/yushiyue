"""From a simulated user copy to a real Requests object: intercept BEFORE any transport."""

import json
import os
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from ysy.clipboard import ClipboardBusy
from ysy.intake import LinkInbox, tomorrow
from ysy.model import HOST, venue_link
from ysy.webapp import make_app

ORIGINAL = requests.sessions.Session.request


class Source:
    counter = 100
    reads = 0

    def sequence(self):
        return self.counter

    def receive(self, version):
        assert version == self.counter
        self.reads += 1
        return venue_link(
            f"http://{HOST}/weixinordernewv7.aspx?orderdate={tomorrow()}&lxbh=A&wxkey=FAKE+ONLY%2BVALUE%2F%3D"
        )


@pytest.mark.parametrize(
    "response",
    [
        "ok",
        "full",
        "empty",
        "time_only",
        "unknown_columns",
        "unauthorized",
        "redirect",
        "throttle",
        "protocol_error",
        "network",
        "invalid",
        "not_bool",
        "broken_table",
    ],
)
def test_typed_link_only_sends_approved_query(monkeypatch, engine, response):
    source = Source()
    box = LinkInbox(source, interval=0.01)
    app = make_app(engine, "scope", lambda: "http://localhost", inbox=box)
    c = app.test_client()
    c.environ_base["HTTP_X_YU_SESSION"] = "scope"
    sent = []

    def no_wire(_session, req, **kw):
        sent.append(req.method)
        url = urlsplit(req.url)
        assert url.scheme == "http" and url.netloc == HOST and url.path == "/GetForm.aspx"
        assert kw.get("verify") is not False and kw["allow_redirects"] is False
        params = parse_qs(url.query)
        assert params["wxkey"] == ["FAKE+ONLY+VALUE/="]
        assert params["searchparam"] == ["orderdate=" + tomorrow() + "|lxbh=A"]
        if response == "protocol_error":
            raise requests.exceptions.ContentDecodingError("FAKE + private marker")
        if response == "network":
            raise requests.ReadTimeout("FAKE + private marker")
        r = requests.Response()
        r.status_code = {"redirect": 302, "throttle": 429, "unauthorized": 403}.get(response, 200)
        r._content_consumed = True
        rows = [{"timemc": "08:00", "endtimemc": "8:30", "c2": "i"}]
        if response == "empty":
            rows = []
        elif response == "broken_table":
            rows = [{"unsupported": "FAKE_INTERNAL"}]
        elif response == "full":
            rows[0]["c2"] = "occupied"
        elif response in ("time_only", "unknown_columns"):
            rows[0].pop("c2")
            if response == "unknown_columns":
                rows[0]["c99"] = "i"
        payload = [
            "true" if response == "not_bool" else True,
            json.dumps(dict(rows=rows, untrusted="FAKE_INTERNAL")),
        ]
        r._content = b"<html>FAKE</html>" if response == "invalid" else json.dumps(payload).encode()
        return r

    monkeypatch.setattr(requests.sessions.Session, "request", ORIGINAL)
    monkeypatch.setattr(requests.sessions.Session, "send", no_wire)
    try:
        status = c.post("/api/links/open", json={"action": "next", "confirm_import": True}).json
        source.counter += 1
        box.thread.join(2)
        assert source.reads == 1 and sent == []
        ticket = status["ticket"]
        info = c.post("/api/links/status", json={"ticket": ticket})
        assert info.json["state"] == "ready" and "FAKE" not in info.text
        r = c.post(
            "/api/check",
            json={"hall": "A", "confirm_live": True, "confirm_http": True, "link_ticket": ticket},
        )
        assert sent == ["GET"]
        readable = response in ("ok", "full")
        assert r.status_code == (200 if readable else 422)
        assert "FAKE" not in r.text and not engine.store.jobs()
        if readable:
            assert r.json["intake"]["verified"] == dict(hall="A", date=tomorrow(), slots=1)
        else:
            assert not box.review and box.state == "ready"
            if response == "redirect":
                assert "跳转" in r.json["error"]
            assert "HTTPS" not in r.json["error"]
        assert all(
            "FAKE" not in c.get("/api/" + url).text
            for url in ("state", "logs.csv", "history.csv", "backup")
        )
    finally:
        box.close()


def test_cancel_when_clipboard_busy():
    started = threading.Event()

    class Busy(Source):
        def receive(self, version):
            started.set()
            raise ClipboardBusy()

    source = Busy()
    box = LinkInbox(source, interval=0.01)
    try:
        ticket = box.begin({"action": "next", "confirm_import": True})["ticket"]
        source.counter += 1
        assert started.wait(2)
        box.forget(ticket)
        box.thread.join(1)
        assert not box.thread.is_alive() and not box.link and not box.ticket
    finally:
        box.close()


@pytest.mark.skipif(os.name != "nt", reason="Requires native Windows wide characters")
def test_real_memory_synthetic_clipboard():
    from tools.native_copy_check import probe

    r = probe()
    assert r["ok"] and r["key_exact"] and not r["user_clipboard_access"]
