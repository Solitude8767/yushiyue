"""Isolated interactive UI tests. Only artificial data on stdin: never a system clipboard."""

import sys
import tempfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy.engine import Engine
from ysy.intake import LinkInbox, tomorrow
from ysy.model import HOST, SLOTS, Problem, venue_link
from ysy.provider import DemoProvider, QueryError
from ysy.remembered import RememberedKey
from ysy.store import Store
from ysy.webapp import Host


def blocked(*_args, **_kwargs):
    print("Unexpected remote operation", file=sys.stderr)
    raise AssertionError("No remote operations permitted")


class SyntheticClipboard:
    serial = 1
    which = "other"

    def sequence(self):
        return self.serial

    def receive(self, expected):
        if self.serial != expected:
            raise Problem("复制内容已经变化。")
        url = f"http://{HOST}"
        return venue_link(
            {
                "link": f"{url}/weixinordernewv7.aspx?lxbh=A&orderdate={tomorrow()}&wxkey=OFFLINE_SAMPLE%2BEXACT%3D",
                "intro": f"{url}/intro?wxkey=OFFLINE_SAMPLE%2BEXACT%3D",
                "missing": f"{url}/intro?lxbh=A",
                "stale": f"{url}/weixinordernewv7.aspx?orderdate=2000-01-01&wxkey=OFFLINE_SAMPLE%2BEXACT%3D",
                "denied": f"{url}/intro?wxkey=OFFLINE_SAMPLE_DENIED",
                "other": "unrelated clipboard text",
            }[self.which]
        )


class CheckOnly:
    def __init__(self, plan, value):
        if "order" in plan:
            blocked()
        self.value = value

    def query(self):
        if self.value == "OFFLINE_SAMPLE_DENIED":
            raise QueryError("演练：平台拒绝查询，请确认凭据。")
        if self.value not in ("OFFLINE_SAMPLE+EXACT=", "SYNTHETIC_MARKER"):
            blocked()
        return {slot: {2, 3} for slot in SLOTS}

    def submit(self, *_):
        blocked()

    def close(self):
        self.value = ""


def local_client(plan, key, settings):
    return DemoProvider(plan, key, settings) if plan["mode"] == "demo" else CheckOnly(plan, key)


requests.Session.request = blocked
with tempfile.TemporaryDirectory(prefix="yu-browser-") as temp:
    db = Store(temp)
    engine = Engine(db, make_client=local_client, demo_timing=(0.25, 2.5))
    source = SyntheticClipboard()
    slot = RememberedKey(temp) if sys.platform == "win32" else None
    host = Host(engine, inbox=LinkInbox(source, interval=0.03, vault=slot))
    print(host.start(), flush=True)
    try:
        for text in sys.stdin:
            if text.strip() == "stop":
                break
            if text.strip() in ("link", "missing", "intro", "other", "denied", "stale"):
                source.which = text.strip()
                source.serial += 1
    finally:
        host.close()
        engine.shutdown()
        db.close()
