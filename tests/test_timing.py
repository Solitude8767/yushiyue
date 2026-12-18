"""Milliseconds at the setting boundary; seconds only inside the scheduler and transport."""

import json
import threading
from types import SimpleNamespace

import pytest
from conftest import data, done

from ysy import provider as transport
from ysy.model import DEFAULT, TIMING_LIMITS, Problem
from ysy.provider import Feed, QueryError
from ysy.store import Store


def live():
    return data(mode="live", wxkey="OFFLINE_PROBE", confirm_http=True, confirm_live=True)


def test_clean_settings_api_metadata_and_backup(api):
    meta = api.get("/api/meta").json
    prefs = api.get("/api/state").json["settings"]
    assert prefs == DEFAULT == meta["defaults"]
    assert [prefs[key] for key in ("timeout", "interval_ms", "max_wait")] == [3, 150, 30]
    assert "interval" not in prefs
    assert meta["timing_limits"] == {k: list(v) for k, v in TIMING_LIMITS.items()}
    backup = api.get("/api/backup").json
    assert backup["settings"]["interval_ms"] == 150
    assert backup["settings"]["interval"] == 1
    assert api.post("/api/restore", json=backup).status_code == 200
    assert api.get("/api/state").json["settings"] == prefs


@pytest.mark.parametrize("value", [None, 0, -1, 99, 60001, 150.5, 150.0, True, False, "150", [], {}])
def test_bad_poll_ms_does_not_modify_preferences(api, value):
    valid = api.post("/api/settings", json=dict(DEFAULT, interval_ms=728)).json
    result = api.post("/api/settings", json=dict(DEFAULT, interval_ms=value))
    assert result.status_code == 400 and "毫秒" in result.json["error"]
    assert api.get("/api/state").json["settings"] == valid


@pytest.mark.parametrize(
    "ms,old_s", [(100, 1), (150, 1), (997, 1), (1000, 1), (1001, 2), (5235, 6), (60000, 60)]
)
def test_precision_on_disk_and_restore_and_rounded_old_reader(ms, old_s, tmp_path):
    original = Store(tmp_path)
    try:
        current = original.settings(dict(DEFAULT, interval_ms=ms, theme="dark", timeout=4, max_wait=47))
        copy = original.backup()
        raw = json.loads(original.db.execute("select body from prefs where id=1").fetchone()[0])
        assert raw == copy["settings"] == dict(current, interval=old_s)
        assert "interval" not in current
    finally:
        original.close()
    reopened = Store(tmp_path)
    try:
        assert reopened.preferences() == current
        reopened.settings(DEFAULT)
        reopened.restore(copy)
        assert reopened.preferences() == current and reopened.backup() == copy
    finally:
        reopened.close()


@pytest.mark.parametrize("sec", [1, 2, 17, 60])
def test_seconds_only_legacy_storage_is_non_destructive_and_not_double_converted(db, sec):
    legacy = dict(DEFAULT, theme="dark", notify=False, timeout=6, max_wait=31, interval=sec)
    del legacy["interval_ms"]
    text = json.dumps(legacy)
    with db.db:
        db.db.execute("insert into prefs values(1,?)", (text,))
    value = db.preferences()
    assert value == dict(
        DEFAULT, theme="dark", notify=False, timeout=6, max_wait=31, interval_ms=sec * 1000
    )
    assert db.db.execute("select body from prefs where id=1").fetchone()[0] == text
    db.settings(dict(value, notify=True))
    assert db.preferences()["interval_ms"] == sec * 1000
    db.restore({"format": "ys-1", "settings": legacy, "templates": []})
    assert db.preferences() == value


@pytest.mark.parametrize(
    "patch",
    [
        {"interval_ms": 99},
        {"interval_ms": None},
        {"interval_ms": True},
        {"interval": 2, "interval_ms": 150},
        {"interval": False},
        {"interval": 61},
        {"interval": 0},
    ],
)
def test_ambiguous_or_invalid_legacy_backup_is_rejected_atomically(db, patch):
    db.save_template(data(name="keep"))
    good = db.backup()
    with pytest.raises(Problem):
        db.restore(dict(good, settings={**good["settings"], **patch}, templates=[]))
    assert db.backup() == good


def test_settings_api_rejects_seconds_as_input_so_150_never_means_seconds(api):
    stale = dict(DEFAULT, interval=2)
    assert api.post("/api/settings", json=stale).status_code == 400
    del stale["interval_ms"]
    assert api.post("/api/settings", json=stale).status_code == 400
    assert api.get("/api/state").json["settings"] == DEFAULT


@pytest.mark.parametrize(
    "source,ms", [(50, 100), (150, 150), (179.1, 180), (1165, 1165), (60111, 60000)]
)
def test_v6_millisecond_field_never_goes_through_seconds(db, source, ms):
    legacy = {
        "version": 1,
        "advanced": {
            "by_hall": {h: {"selected_places": [3, 4]} for h in ("A", "G", "Y")},
            "request_timeout": 3,
            "max_wait_available_seconds": 30,
            "poll_interval_ms": source,
        },
    }
    result = db.import_legacy(legacy)
    assert result["interval_ms"] == ms and result["timeout"] == 3 and result["max_wait"] == 30
    assert db.preferences() == result


@pytest.mark.parametrize("ms", [100, 150, 317, 1501])
def test_feed_and_delay_receive_same_fractional_seconds_with_no_submission(monkeypatch, engine, ms):
    engine.store.settings(dict(DEFAULT, interval_ms=ms))
    received = []
    seen = []

    class Local:
        def __init__(self, cfg, key, settings):
            assert settings["interval_ms"] == ms

        def close(self):
            pass

        def submit(self, *_):
            pytest.fail("unexpected order")

    def capture(self, client, interval, cancelled):
        assert not cancelled()
        received.append(interval)
        if len(received) == 1:
            return {}
        raise QueryError("模拟限流", False)

    def pause(batch, seconds):
        seen.append(seconds)

    monkeypatch.setattr(Feed, "fetch", capture)
    monkeypatch.setattr(engine, "_pause", pause)
    engine.make_client = Local
    (j,) = done(engine, engine.create(live()))
    assert received == [ms / 1000, ms / 1000] and seen == [ms / 1000]
    assert j["status"] == "failed" and not j["attempts"]


def test_high_interval_clipped_to_remaining_execution_window(monkeypatch, engine):
    engine.store.settings(dict(DEFAULT, interval_ms=60000, max_wait=5))
    pauses = []

    class Never:
        def query(self):
            return {}

        def close(self):
            pass

    engine.make_client = lambda *_: Never()

    def pause(batch, seconds):
        pauses.append(seconds)
        engine.stop(batch.jobs[0]["batch"], by_batch=True)

    monkeypatch.setattr(engine, "_pause", pause)
    (j,) = done(engine, engine.create(live()))
    assert len(pauses) == 1 and 0 < pauses[0] <= 5
    assert j["status"] == "stopped" and not j["attempts"]


def test_cancellable_wait_keeps_running_task_settings(engine, monkeypatch):
    woke = threading.Event()
    pause_delays = []
    pause = engine._pause

    def measured(batch, seconds):
        pause_delays.append(seconds)
        woke.set()
        pause(batch, seconds)

    monkeypatch.setattr(engine, "_pause", measured)

    class Local:
        def query(self):
            # Change the settings during a task; it must retain its original snapshot.
            engine.store.settings(dict(DEFAULT, interval_ms=187))
            return {}

        def close(self):
            pass

    engine.store.settings(dict(DEFAULT, interval_ms=15000))
    engine.make_client = lambda *_: Local()
    result = engine.create(live())
    assert woke.wait(2)
    assert engine.stop(result["batch"], by_batch=True) == 1
    (j,) = done(engine, result)
    assert pause_delays == [15.0] and j["status"] == "stopped" and j["queries"] == 1
    assert engine.store.preferences()["interval_ms"] == 187


def test_shared_feed_is_not_refetched_before_delay_after_response(monkeypatch):
    now = [0.0]
    calls = []

    def query():
        calls.append(now[0])
        now[0] += 0.21
        return {"slot": {1}}

    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: now[0]))
    feed = Feed()

    def read():
        return feed.fetch(SimpleNamespace(query=query), 0.15, lambda: False)

    one = read()
    now[0] = 0.359
    assert read() is one and len(calls) == 1
    now[0] = 0.361
    assert read() is not one and calls == [0, 0.361]
