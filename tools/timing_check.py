"""Offline measurement of the real scheduling path. No network, no order, no user data."""

import argparse
import json
import socket
import statistics
import sys
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy import VERSION
from ysy.engine import Engine
from ysy.model import HOST, SLOTS, now
from ysy.store import Store
from ysy.webapp import make_app


def main():
    # Only run as a stand-alone CLI. Patch transport before creating an engine.
    p = argparse.ArgumentParser()
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--interval-ms", type=int)
    p.add_argument("--full", action="store_true")
    p.add_argument("--response-ms", type=int, default=0)
    p.add_argument("--code", type=int, default=200)
    p.add_argument("--expect", default=VERSION)
    a = p.parse_args()
    if not __debug__ or VERSION != a.expect:
        raise SystemExit("Use Python without -O and check the expected version.")
    if not (2 <= a.rounds <= 200 and 0 <= a.response_ms <= 3000 and a.code in (200, 429)):
        p.error("Check rounds, response delay and simulated status.")
    if a.interval_ms is not None and not (100 <= a.interval_ms <= 60000):
        p.error("Invalid interval_ms")
    if VERSION != "7.3.0" and a.interval_ms is not None:
        p.error("Millisecond override requires 7.3.")
    starts = []
    ends = []
    timeouts = []
    network = []
    non_query = []
    boundary = threading.Event()

    def no_network(*args, **kwargs):
        network.append("unexpected")
        raise AssertionError("network prohibited")

    socket.socket.connect = no_network
    socket.create_connection = no_network

    def offline(self, req, **kw):
        u = urlsplit(req.url)
        if (req.method, u.scheme, u.hostname, u.path) != ("GET", "http", HOST, "/GetForm.aspx"):
            non_query.append(req.method)
            raise AssertionError("unexpected request")
        assert kw["allow_redirects"] is False and not kw["proxies"]
        starts.append(time.monotonic())
        timeouts.append(kw["timeout"])
        if a.response_ms:
            time.sleep(a.response_ms / 1000)
        result = requests.Response()
        result.status_code = a.code
        result._content = json.dumps(
            [True, {"rows": [{"timemc": "08:00", "endtimemc": "08:30", "c2": "i"}]}]
        ).encode()
        result._content_consumed = True
        ends.append(time.monotonic())
        if len(starts) >= a.rounds:
            boundary.set()
        return result

    requests.Session.send = offline
    with tempfile.TemporaryDirectory(prefix="ys-poll-lab-") as root:
        store = Store(root)
        e = Engine(store)
        try:
            app = make_app(e, "local", lambda: "http://localhost")
            c = app.test_client()
            c.environ_base["HTTP_X_YU_SESSION"] = "local"
            default = c.get("/api/meta").json["defaults"]
            prefs = c.get("/api/state").json["settings"]
            assert prefs == default
            if a.interval_ms:
                r = c.post("/api/settings", json={**prefs, "interval_ms": a.interval_ms})
                assert r.status_code == 200
                prefs = store.preferences()
            ms = prefs["interval_ms"] if "interval_ms" in prefs else prefs["interval"] * 1000
            if VERSION == "7.3.0":
                assert [prefs["timeout"], ms, prefs["max_wait"]] == [3, a.interval_ms or 150, 30]
            else:
                assert [prefs["timeout"], ms, prefs["max_wait"]] == [6, 2000, 30]
            window = prefs["max_wait"]
            lower_bound_ms = (a.rounds - 1) * ms + a.rounds * a.response_ms
            if not a.full and a.code == 200 and lower_bound_ms >= window * 1000:
                p.error("Requested rounds exceed the task window; reduce --rounds or use --full.")
            begin = time.monotonic()
            result = e.create(
                dict(
                    mode="live",
                    date=(now().date() + timedelta(days=1)).isoformat(),
                    hall="A",
                    instant=True,
                    order={SLOTS[-2]: 1},
                    priority=[2, 1],
                    wxkey="SYNTHETIC_OFFLINE_ONLY",
                    confirm_live=True,
                    confirm_http=True,
                )
            )
            if not a.full and a.code == 200:
                assert boundary.wait(window + 4), store.jobs()[0]["status"]
                e.stop(result["batch"], by_batch=True)
            while time.monotonic() - begin < window + 6:
                with e.lock:
                    if not e.batches:
                        break
                time.sleep(0.005)
            elapsed = time.monotonic() - begin
            assert not e.batches
            j = store.jobs()[0]
            assert not network and not non_query and not j["attempts"]
            assert starts and len(starts) == len(ends) and set(timeouts) == {prefs["timeout"]}
            if a.code == 429:
                assert len(starts) == 1 and j["status"] == "failed"
            elif a.full:
                assert window - 0.05 <= elapsed < window + a.response_ms / 1000 + 1
                if ms + a.response_ms < 1000 * (window - 1):
                    assert len(starts) > 1
                if ms >= window * 1000:
                    assert len(starts) == 1
                if j["status"] == "interrupted":
                    assert a.response_ms and elapsed >= window + 0.99
                else:
                    assert j["status"] == "empty"
                assert starts[-1] - starts[0] < window + 0.01
            else:
                assert len(starts) == a.rounds and j["status"] == "stopped"
            gaps = [round((x - y) * 1000, 3) for x, y in zip(starts[1:], ends)]
            if gaps:
                assert min(gaps) >= ms - 0.02
            out = dict(
                version=VERSION,
                synthetic_only=True,
                settings={"timeout_s": prefs["timeout"], "poll_ms": ms, "max_wait_s": prefs["max_wait"]},
                intercept_status=a.code,
                response_ms=a.response_ms,
                network_calls=len(network),
                requests_intercepted=len(starts),
                non_query_requests=len(non_query),
                order_attempts=len(j["attempts"]),
                observed_timeout_s=sorted(set(timeouts)),
                after_response_gaps_ms=gaps,
                median_gap_ms=statistics.median(gaps) if gaps else None,
                total_s=round(elapsed, 3),
                last_query_relative_s=round(starts[-1] - starts[0], 4),
                result=j["status"],
            )
        finally:
            e.shutdown()
            store.close()
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
