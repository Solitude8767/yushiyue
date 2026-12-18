"""One-click regression tests: per-test synthetic inputs, temporary folders and no network."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from conftest import data

from ysy import intake, remembered
from ysy.intake import LinkInbox, tomorrow
from ysy.model import HOST, SLOTS, Problem
from ysy.provider import QueryError
from ysy.remembered import RememberedKey
from ysy.webapp import make_app

KEY = "LOCAL_TEST_VALUE+ENCODED/="
SECOND = "ANOTHER_SYNTHETIC_VALUE"
LINK = f"http://{HOST}/intro?lxbh=Y&wxkey=LOCAL_TEST_VALUE%2BENCODED%2F%3D"
PERMIT = dict(confirm_live=True, confirm_http=True, hall="A")
SAVE = dict(hall="A", confirm_save=True, days=1)
RECALL = dict(**PERMIT, confirm_recall=True)
native = pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI integration")


@pytest.fixture
def slot(tmp_path, monkeypatch):
    if os.name != "nt":
        # Only for non-Windows contract tests, never included in desktop builds.
        opaque = {}

        def protect(value, header, *, opening):
            if opening:
                try:
                    return opaque[(header, value)]
                except KeyError:
                    raise ValueError from None
            ticket = os.urandom(48)
            opaque[(header, ticket)] = value
            return ticket

        monkeypatch.setattr(remembered, "_protect", protect)
    return RememberedKey(tmp_path)


class NoClipboard:
    def sequence(self):
        pytest.fail("One click must not touch clipboard")

    def receive(self, *_):
        pytest.fail("No fallback clipboard read")


@pytest.fixture
def desk(slot):
    box = LinkInbox(NoClipboard(), vault=slot)
    yield box
    box.close()


def fake_check(payload):
    assert payload["wxkey"] in (KEY, SECOND)
    return dict(hall=payload["hall"], date=tomorrow(), message="fixture", slots=1)


def verified(box, value=KEY):
    ticket = box.begin(dict(action="manual", link=value, confirm_import=True))["ticket"]
    box.verify(ticket, PERMIT, fake_check)
    return ticket


def api_for(engine, desk):
    browser = make_app(engine, "local", lambda: "http://localhost", inbox=desk).test_client()
    browser.environ_base["HTTP_X_YU_SESSION"] = "local"
    return browser


@native
def test_two_windows_processes_round_trip_only_a_synthetic_value(slot):
    saved = slot.save(KEY, 1)
    assert KEY.encode() not in slot.path.read_bytes()
    script = """
from pathlib import Path
from sys import argv
from ysy.remembered import RememberedKey
s=RememberedKey(Path(argv[1]))
assert s.recall(argv[2])[0]=='LOCAL_TEST_VALUE+ENCODED/='
s.erase(argv[2])
assert s.status()=={'state':'empty'}
"""
    subprocess.run(
        [sys.executable, "-B", "-c", script, str(slot.path.parent), saved["id"]],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        timeout=15,
        check=True,
    )
    assert not slot.path.exists()


def test_manual_link_and_paste_share_target_rules(desk, slot):
    for action in ("manual", "paste"):
        info = desk.begin(dict(action=action, link=LINK, confirm_import=True))
        assert not info["manual"] and info["hall"] == "Y"
        assert KEY not in json.dumps(info) and not slot.path.exists()
        desk.reset()
        with pytest.raises(Problem):
            desk.begin(
                dict(action=action, link=LINK.replace(HOST, "unrelated.invalid"), confirm_import=True)
            )
        assert not desk.ticket and not slot.path.exists()


def test_consent_verified_ticket_and_current_hall_are_all_required(desk, slot, monkeypatch):
    ticket = desk.begin(dict(action="manual", link=KEY, confirm_import=True))["ticket"]
    assert desk.status(ticket)["manual"] and not desk.status(ticket)["remembered"]
    with pytest.raises(Problem):
        desk.remember(dict(SAVE, ticket=ticket))
    desk.verify(ticket, PERMIT, fake_check)
    for altered in (
        {"confirm_save": 1},
        {"confirm_save": False},
        {"hall": "G"},
        {"ticket": "stale"},
        {"wxkey": SECOND},
        {"replace_id": "old"},
    ):
        with pytest.raises(Problem):
            desk.remember(dict({**SAVE, "ticket": ticket}, **altered))
    monkeypatch.setattr(intake, "tomorrow", lambda: "2100-01-02")
    with pytest.raises(Problem):
        desk.remember(dict(SAVE, ticket=ticket))
    assert not slot.path.exists()


@pytest.mark.parametrize("invalid", [0, 2, 8, 1.0, True, None, "7", 100000])
def test_save_lifetime_cannot_be_forged(desk, slot, invalid):
    ticket = verified(desk)
    with pytest.raises(Problem):
        desk.remember(dict(SAVE, ticket=ticket, days=invalid))
    assert not slot.path.exists()


def test_save_replace_and_forget_are_version_bound(desk, slot):
    initial = verified(desk)
    saved = desk.remember(dict(SAVE, ticket=initial))["saved"]
    assert set(saved) == {"id", "state", "expires", "until"}
    assert KEY.encode() not in slot.path.read_bytes()
    assert desk.status(initial)["remembered"]
    with pytest.raises(Problem):
        desk.remember(dict(SAVE, ticket=initial, replace_id=saved["id"]))
    desk.reset()
    fresh = verified(desk, SECOND)
    with pytest.raises(Problem):
        desk.remember(dict(SAVE, ticket=fresh))
    assert slot.recall(saved["id"])[0] == KEY
    other = desk.remember(dict(SAVE, ticket=fresh, days=7, replace_id=saved["id"]))["saved"]
    assert other["id"] != saved["id"] and slot.recall(other["id"])[0] == SECOND
    assert other["expires"] - saved["expires"] >= 6 * 86400
    for request in (
        {"saved_id": saved["id"], "confirm_forget": True},
        {"saved_id": other["id"]},
        {"saved_id": other["id"], "confirm_forget": 1},
    ):
        with pytest.raises(Problem):
            desk.forget_saved(request)
    assert slot.status() == other
    assert desk.forget_saved(dict(saved_id=other["id"], confirm_forget=True))["cleared"]
    assert not slot.path.exists() and desk.link is None
    with pytest.raises(Problem):
        desk.status(fresh)


def test_startup_and_metadata_do_not_unseal_or_check(desk, engine, slot, monkeypatch):
    saved = slot.save(KEY, 1)

    def fail(*args, **kwargs):
        pytest.fail("No credential access, clipboard or provider on startup")

    monkeypatch.setattr(remembered, "_protect", fail)
    engine.make_client = fail
    client = api_for(engine, desk)
    assert client.get("/api/meta").json["saved_key"] == saved
    assert client.get("/api/links/saved").json == saved
    assert client.post("/api/links/forget", json={"reset": True}).status_code == 200
    assert client.get("/api/links/saved").headers["Cache-Control"] == "no-store"
    assert desk.link is None and not engine.store.jobs()
    for patch in (
        {"confirm_http": False},
        {"confirm_recall": 1},
        {"confirm_live": False},
        {"hall": "X"},
        {"saved_id": None},
        {"saved_id": "expired"},
        {"wxkey": KEY},
        {"order": {}},
    ):
        r = client.post("/api/links/recall", json=dict({**RECALL, "saved_id": saved["id"]}, **patch))
        assert r.status_code in (400, 409) and KEY not in r.text
    # Even deletion never needs to see the protected contents.
    desk.forget_saved(dict(saved_id=saved["id"], confirm_forget=True))
    assert not slot.path.exists()


def test_web_only_and_unauthorized_requests_are_denied(engine, api, desk, slot):
    assert api.get("/api/meta").json["saved_key"] == {"state": "disabled"}
    for path, body in (
        ("recall", RECALL),
        ("remember", SAVE),
        ("forget-saved", {"confirm_forget": True}),
    ):
        assert api.post("/api/links/" + path, json=body).status_code == 409
    slot.save(KEY, 1)
    client = api_for(engine, desk)
    for bad in ({"X-Yu-Session": "wrong"}, {"Origin": "http://unrelated.invalid"}):
        assert client.get("/api/links/saved", headers=bad).status_code == 403
        for op in ("remember", "recall", "forget-saved"):
            assert client.post("/api/links/" + op, headers=bad, json={}).status_code == 403
    assert slot.path.exists() and not desk.ticket


def test_real_routes_cold_reopen_only_one_query_no_order_or_export(engine, slot):
    operations = []

    class ReadOnly:
        def __init__(self, cfg, key, settings):
            assert key == KEY and "order" not in cfg and cfg["date"] == tomorrow()
            self.hall = cfg["hall"]

        def query(self):
            operations.append(self.hall)
            return {SLOTS[0]: {1, 2}}

        def close(self):
            pass

        def submit(self, *_):
            pytest.fail("Order attempted by read-only check")

    engine.make_client = ReadOnly
    first = LinkInbox(NoClipboard(), vault=slot)
    c = api_for(engine, first)
    try:
        reply = c.post("/api/links/open", json=dict(action="paste", link=LINK, confirm_import=True))
        ticket = reply.json["ticket"]
        assert reply.json["hall"] == "Y" and "LOCAL_TEST" not in reply.text
        assert c.post("/api/check", json=dict(PERMIT, link_ticket=ticket)).status_code == 200
        assert not slot.path.exists()
        res = c.post("/api/links/remember", json=dict(SAVE, ticket=ticket))
        assert res.status_code == 200 and "LOCAL_TEST" not in res.text
        saved = res.json["saved"]
        assert operations == ["A"]
    finally:
        first.close()
    fresh = LinkInbox(NoClipboard(), vault=RememberedKey(slot.path.parent))
    try:
        c = api_for(engine, fresh)
        assert c.post("/api/links/status", json={"ticket": ticket}).status_code == 410
        assert c.get("/api/meta").json["saved_key"] == saved
        assert operations == ["A"]
        response = c.post("/api/links/recall", json=dict(RECALL, hall="G", saved_id=saved["id"]))
        assert response.status_code == 200 and "LOCAL_TEST" not in response.text
        new = response.json["intake"]
        assert operations == ["A", "G"] and new["ticket"] != ticket
        assert new["recalled"] and new["remembered"] and not new["keep"] and not new["manual"]
        assert new["verified"] == dict(hall="G", date=tomorrow(), slots=1)
        assert not new["hall"] and not new["date"] and 0 < new["remaining"] <= 1800
        assert c.post("/api/links/recall", json=dict(RECALL, saved_id=saved["id"])).status_code == 409
        assert (
            c.post(
                "/api/links/remember",
                json=dict(SAVE, ticket=new["ticket"], hall="G", replace_id=saved["id"]),
            ).status_code
            == 409
        )
        for patch in ({"confirm_live": False}, {"confirm_http": False}, {"hall": "A"}):
            request = data(
                mode="live", link_ticket=new["ticket"], **dict({**PERMIT, "hall": "G"}, **patch)
            )
            assert c.post("/api/tasks", json=request).status_code in (400, 409)
        assert operations == ["A", "G"] and not engine.store.jobs()
        for route in ("state", "backup", "history.csv", "logs.csv", "logs"):
            response = c.get("/api/" + route)
            assert response.status_code == 200
            assert not any(
                token in response.text
                for token in ("LOCAL_TEST", new["ticket"], ticket, saved["id"], "dpapi")
            )
        assert slot.status() == saved
        wiped = c.post("/api/links/forget-saved", json={"saved_id": saved["id"], "confirm_forget": True})
        assert wiped.json["cleared"] and not slot.path.exists()
        assert c.post("/api/links/status", json={"ticket": new["ticket"]}).status_code == 410
        assert c.post("/api/links/recall", json=dict(RECALL, saved_id=saved["id"])).status_code == 410
    finally:
        fresh.close()


@pytest.mark.parametrize("case", ["refused", "empty", "timeout", "exception"])
def test_check_failure_cannot_restore_an_old_success(desk, slot, case, engine):
    saved = slot.save(KEY, 1)

    class Failure:
        closed = False

        def query(self):
            if case == "empty":
                return {}
            if case == "exception":
                raise RuntimeError(KEY)
            raise QueryError("平台拒绝查询。", retry=case == "timeout")

        def close(self):
            self.closed = True

    client = Failure()
    engine.make_client = lambda *_: client
    c = api_for(engine, desk)
    r = c.post("/api/links/recall", json=dict(RECALL, saved_id=saved["id"]))
    assert r.status_code == (500 if case == "exception" else 422)
    assert KEY not in r.text and KEY not in c.get("/api/logs").text
    assert client.closed and not desk.ticket and not desk.link and not desk.review
    assert slot.status() == saved and not engine.store.jobs()


def test_wrong_response_or_rollover_aborts_recall(desk, slot):
    saved = slot.save(KEY, 1)
    for mismatch in ({"hall": "Y"}, {"date": "1999-01-01"}):
        with pytest.raises(Problem):
            desk.recall(
                dict(RECALL, saved_id=saved["id"]), lambda body: dict(fake_check(body), **mismatch)
            )
        assert not desk.ticket and not desk.link


def test_forget_during_query_does_not_reactivate_a_secret(desk, slot):
    saved = slot.save(KEY, 1)
    start = threading.Event()
    finish = threading.Event()
    results = []

    def pending(payload):
        start.set()
        assert finish.wait(4)
        return fake_check(payload)

    def worker():
        try:
            results.append(desk.recall(dict(RECALL, saved_id=saved["id"]), pending))
        except Problem as e:
            results.append(e.code)

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert start.wait(3)
        with pytest.raises(Problem):
            desk.recall(dict(RECALL, saved_id=saved["id"]), fake_check)
        assert desk.forget_saved(dict(saved_id=saved["id"], confirm_forget=True))["cleared"]
        new = verified(desk, SECOND)
    finally:
        finish.set()
        thread.join(5)
    assert results == [410] and not slot.path.exists()
    assert desk.status(new)["verified"] and desk.link.key == SECOND


def test_expiry_does_not_slide_or_extend_a_short_remaining_lifetime(desk, slot):
    clock = [1797500000]
    slot.clock = lambda: clock[0]
    saved = slot.save(KEY, 1)
    clock[0] += 86400 - 15
    report = desk.recall(dict(RECALL, saved_id=saved["id"]), fake_check)
    assert 0 < report["intake"]["remaining"] <= 15 and slot.status() == saved
    desk.reset()
    clock[0] += 15
    assert slot.status() == {"state": "empty", "expired": True}
    assert not slot.path.exists()
    with pytest.raises(Problem):
        desk.recall(dict(RECALL, saved_id=saved["id"]), fake_check)
    assert not desk.ticket


@pytest.mark.parametrize("damage", ["bad-magic", "header", "ciphertext", "too-large", "empty", "future"])
def test_unreadable_record_never_reaches_the_provider(slot, desk, damage):
    slot.clock = lambda: 1797500000
    slot.save(KEY, 1)
    raw = bytearray(slot.path.read_bytes())
    if damage == "bad-magic":
        raw[0] ^= 1
    elif damage == "header":
        raw[12] = 7
    elif damage == "ciphertext":
        raw[-1] ^= 1
    elif damage == "too-large":
        raw = b"x" * 20000
    elif damage == "empty":
        raw = b""
    elif damage == "future":
        slot.clock = lambda: 1797400000
    slot.path.write_bytes(raw)
    status = slot.status()
    with pytest.raises(Problem) as error:
        desk.recall(dict(RECALL, saved_id=status.get("id")), lambda *_: pytest.fail("unexpected query"))
    assert KEY not in str(error.value) and not desk.link
    desk.forget_saved(dict(saved_id=status.get("id"), confirm_forget=True))
    assert not slot.path.exists()


@pytest.mark.parametrize("failure", ["seal", "verify", "write", "rename"])
def test_failure_preserves_old_record_and_never_falls_back_to_plaintext(slot, monkeypatch, failure):
    saved = slot.save(KEY, 7)
    original = slot.path.read_bytes()

    def stop(*args, **kwargs):
        raise OSError(SECOND)

    with monkeypatch.context() as m:
        if failure == "seal":
            m.setattr(remembered, "_protect", stop)
        elif failure == "verify":
            m.setattr(remembered, "_protect", lambda *args, **kwargs: b"wrong")
        elif failure == "write":
            m.setattr(remembered.os, "fsync", stop)
        else:
            m.setattr(remembered.os, "replace", stop)
        with pytest.raises(Problem) as error:
            slot.save(SECOND, 1, replace_id=saved["id"])
        assert SECOND not in str(error.value)
    assert not list(slot.path.parent.glob(".ys-key-*"))
    assert slot.path.read_bytes() == original and slot.recall(saved["id"])[0] == KEY


def test_failed_deletion_is_reported_and_no_new_file_is_created(slot, monkeypatch):
    saved = slot.save(KEY, 1)

    def denied(*args, **kwargs):
        raise PermissionError("busy")

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", denied)
        with pytest.raises(Problem):
            slot.erase(saved["id"])
    assert slot.status() == saved
