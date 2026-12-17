"""真实时钟跨分钟验收：不模拟时间、不连接平台，不接触当前用户的应用数据。"""

import json
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy.engine import Engine
from ysy.model import SLOTS, now
from ysy.provider import DemoProvider
from ysy.store import Store


def block(*_a, **_kw):
    raise AssertionError("禁止对外联网")


requests.Session.request = block
start = (now() + timedelta(minutes=3)).replace(second=0, microsecond=0)
instant = []
messages = []


class ClockDemo(DemoProvider):
    def query(self):
        instant.append((now() - start).total_seconds())
        return super().query()


with tempfile.TemporaryDirectory(prefix="yu-schedule-") as temp:
    db = Store(temp)
    e = Engine(db, make_client=ClockDemo, notify=lambda a, b: messages.append([a, b]))
    configuration = dict(
        mode="demo",
        hall="G",
        instant=False,
        clock=start.strftime("%H:%M"),
        date=(start.date() + timedelta(days=1)).isoformat(),
        order={SLOTS[-1]: 1, SLOTS[-2]: 1, SLOTS[-3]: 1},
    )
    ids = e.create(configuration)["ids"]
    e.stop(ids[1])
    print(json.dumps(dict(started=now().isoformat(), scheduled=start.isoformat())), flush=True)
    readings = 0
    while e.batches and now() <= start + timedelta(seconds=12):
        snapshot = db.jobs()
        if now() < start:
            assert not instant and all(not j["attempts"] for j in snapshot)
        readings += 1
        time.sleep(0.75)
    assert e.shutdown()
    records = [db.get(i) for i in ids]
    result = {
        "readings": readings,
        "states": [j["status"] for j in records],
        "queries": len(instant),
        "elapsed_after_start": instant,
        "messages": messages,
    }
    db.close()
    db = Store(temp)
    result["on_reopen"] = [db.get(i)["status"] for i in ids]
    db.close()
    print(json.dumps(result, ensure_ascii=False))
    assert result["states"] == ["success", "stopped", "success"] == result["on_reopen"]
    assert len(instant) == 1 and 0 <= instant[0] < 4.5 and len(messages) == 2
