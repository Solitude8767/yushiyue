"""HTTP compatibility: only a loopback socket and generated fixtures, never a real venue."""

import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from conftest import data, done

from ysy.intake import tomorrow
from ysy.model import HOST
from ysy.provider import ROOT

# Captured before conftest.no_network runs. Only the exact ephemeral fixture below
# can use these methods; attempting DNS or any non-fixture connection fails.
REQUEST = requests.Session.request
CONNECT = socket.socket.connect
KEY = "SYNTHETIC_HTTP+ONE/F="
LINK = f"https://{HOST}/weixinordernewv7.aspx?lxbh=A&wxkey=SYNTHETIC_HTTP%2BONE%2FF%3D"


@pytest.mark.skipif(os.name != "nt", reason="Windows single-instance activation")
def test_in_use_version_cannot_create_second_store(tmp_path, monkeypatch):
    import ctypes
    from types import SimpleNamespace

    import launcher

    messages = []
    activated = threading.Event()
    first = launcher.SingleInstance(tmp_path)
    assert first.first
    try:
        first.listen(activated.set)
        monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *args: messages.append(args))
        monkeypatch.setattr(launcher, "Store", lambda *_: pytest.fail("must not reopen the first store"))
        assert launcher.run(SimpleNamespace(web=False, self_test=None, window_test=None), tmp_path) == 0
        assert activated.wait(1) and len(messages) == 1
        assert "HTTP版" in messages[0][2] and "退出程序" in messages[0][1]
        assert not list(tmp_path.iterdir())
    finally:
        first.close()


def open_link(api):
    r = api.post("/api/links/open", json=dict(action="paste", confirm_import=True, link=LINK))
    assert r.status_code == 200 and "SYNTHETIC" not in r.text
    return r.json["ticket"]


@pytest.mark.parametrize("manual", [True, False])
@pytest.mark.parametrize("value", ["absent", False, None, 1, "true", {}, []])
def test_no_inherited_cleartext_consent(api, engine, manual, value):
    engine.make_client = lambda *_: pytest.fail("permission must be checked before creating a client")
    raw = {"wxkey": KEY} if manual else {"link_ticket": open_link(api)}
    payload = data(mode="live", confirm_live=True, **raw)
    if value != "absent":
        payload["confirm_http"] = value
    for endpoint in ["/api/check", "/api/tasks"]:
        rejected = api.post(endpoint, json=payload)
        assert rejected.status_code == 400 and "HTTP 明文" in rejected.json["error"]
        assert "SYNTHETIC" not in rejected.text
    assert not engine.store.jobs()


@pytest.fixture
def local_http(monkeypatch):
    records = []
    destinations = []
    replies = dict(GET=200, POST=200)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never print URLs, even synthetic ones.

        def respond(self):
            url = urlsplit(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("ascii")
            records.append((self.command, url, self.headers, body))
            if self.command == "GET":
                row = {"timemc": "19:00", "endtimemc": "20:00", "c2": "i"}
                content = json.dumps([True, {"rows": [row]}]).encode()
            else:
                content = b"[true]"
            code = replies[self.command]
            self.send_response(code)
            if 300 <= code < 400:
                self.send_header("Location", replies["location"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = respond
        do_POST = respond

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        target = server.server_address

        def local_dns(host, port, *_a, **_kw):
            if (host, port) != ("26501.koksoft.com", 80):
                pytest.fail("unexpected hostname or transport")
            destinations.append((host, port))
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", target)]

        def only_fixture(sock, address):
            if address != target:
                pytest.fail("non-loopback connection")
            return CONNECT(sock, target)

        monkeypatch.setattr(socket, "getaddrinfo", local_dns)
        monkeypatch.setattr(socket.socket, "connect", only_fixture)
        monkeypatch.setattr(requests.Session, "request", REQUEST)
        monkeypatch.setenv("HTTP_PROXY", "http://blocked.invalid:8765")
        monkeypatch.setenv("HTTPS_PROXY", "http://blocked.invalid:8765")
        thread = threading.Thread(target=server.serve_forever, args=(0.025,), daemon=True)
        thread.start()
        try:
            yield records, replies
        finally:
            server.shutdown()
            thread.join(2)
            assert not thread.is_alive()
            assert destinations == [(HOST, 80)] * len(records)


def test_http_on_wire_from_pasted_text_to_receipt(api, engine, local_http):
    records, _ = local_http
    assert ROOT == "http://26501.koksoft.com"
    receipt = open_link(api)
    payload = data(mode="live", link_ticket=receipt, confirm_live=True, confirm_http=True)
    assert not records
    check = api.post("/api/check", json=payload)
    assert check.status_code == 200 and check.json["intake"]["verified"]["slots"] == 1
    assert [r[0] for r in records] == ["GET"] and not engine.store.jobs()
    # A successful check does not consent to a booking.
    denied = api.post("/api/tasks", json={**payload, "confirm_http": False})
    assert denied.status_code == 400 and len(records) == 1 and not engine.store.jobs()
    response = api.post("/api/tasks", json=payload)
    assert response.status_code == 201
    (job,) = done(engine, response.json)
    assert job["status"] == "success" and job["success"] == [2]
    assert [r[0] for r in records] == ["GET", "GET", "POST"]
    for method, url, headers, body in records:
        assert not url.scheme and not url.netloc and not url.fragment
        assert headers["Host"] == HOST and "no-store" in headers["Cache-Control"]
        assert "Authorization" not in headers and "Proxy-Authorization" not in headers
        assert "SYNTHETIC" not in str(headers)
        if method == "GET":
            assert url.path == "/GetForm.aspx" and not body
            assert parse_qs(url.query) == {
                "datatype": ["viewchangdi4weixinv"],
                "pagenum": ["0"],
                "pagesize": ["0"],
                "searchparam": [f"orderdate={tomorrow()}|lxbh=A"],
                "wxkey": [KEY],
            }
        else:
            assert url.path == "/HomefuntionV2json.aspx" and not url.query
            assert headers["Origin"] == ROOT
            assert headers["Referer"] == ROOT + "/weixinordernewv7.aspx?lxbh=A&orderdate=" + tomorrow()
            assert headers["Content-Type"].startswith("application/x-www-form-urlencoded")
            form = parse_qs(body)
            assert form["wxkey"] == [KEY] and form["funname"] == ["MemberOrderfromWx"]
            assert json.loads(form["searchparam"][0]) == {
                "datestring": tomorrow(),
                "cdstring": "A:2,19:00-20:00;",
                "paytype": "M",
            }
    for route in ["state", "logs", "logs.csv", "history.csv", "backup"]:
        text = api.get("/api/" + route).text
        assert "SYNTHETIC" not in text and receipt not in text and "confirm_http" not in text


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_redirects_never_forward_or_replay(api, engine, local_http, code, method):
    records, replies = local_http
    replies[method] = code
    replies["location"] = {
        301: "/other",
        302: "http://other.invalid/test",
        303: "//other.invalid/test",
        307: f"https://{HOST}/other",
        308: "https://other.invalid/test",
    }[code]
    payload = data(mode="live", wxkey=KEY, confirm_live=True, confirm_http=True)
    if method == "GET":
        response = api.post("/api/check", json=payload)
        assert response.status_code == 422 and "跳转" in response.json["error"]
        assert "other" not in response.text and "SYNTHETIC" not in response.text
        assert [r[0] for r in records] == ["GET"] and not engine.store.jobs()
    else:
        created = api.post("/api/tasks", json=payload)
        assert created.status_code == 201
        (job,) = done(engine, created.json)
        assert job["status"] == "unknown" and not job["success"]
        assert [r[0] for r in records] == ["GET", "POST"]
