"""Offline UI runner. Test data lives only in a new temporary directory."""

import sys
import tempfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy.engine import Engine
from ysy.store import Store
from ysy.webapp import Host


def blocked(*_args, **_kwargs):
    print("Unexpected remote operation", file=sys.stderr)
    raise AssertionError("No remote operations permitted")


requests.Session.request = blocked
with tempfile.TemporaryDirectory(prefix="yu-browser-") as temp:
    db = Store(temp)
    engine = Engine(db, demo_timing=(0.25, 2.5))
    host = Host(engine)
    print(host.start(), flush=True)
    try:
        sys.stdin.readline()
    finally:
        host.close()
        engine.shutdown()
        db.close()
