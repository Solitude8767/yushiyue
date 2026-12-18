"""远端协议适配与纯本地演练。真实网络只存在于 LiveProvider。"""

from __future__ import annotations

import json
import re
import threading
import time
from urllib.parse import urlencode

import requests

from . import VENUE_SCHEME
from .model import HOST, SLOTS, Problem

# 只取复制文本中的凭据，不使用它的协议、路径、主机或跳转地址。
ROOT = f"{VENUE_SCHEME}://{HOST}"
TEMPORARY = "查询暂时失败，正在等待下一轮。"


class QueryError(Exception):
    def __init__(self, reason, retry=False):
        super().__init__(reason)
        self.retry = retry


def normalize_slot(start, end):
    times = []
    for part in [start, end]:
        m = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::00)?", str(part).strip())
        if not m:
            return None
        times.append(f"{int(m[1])}:{m[2]}")
    slot = "-".join(times)
    return slot if slot in SLOTS else None


def parse_availability(payload):
    if not isinstance(payload, list) or len(payload) < 2:
        raise QueryError("平台查询响应格式变化，请核实接口。")
    if payload[0] is False:
        raise QueryError("平台拒绝查询，请检查凭据与访问权限。")
    if payload[0] is not True:
        raise QueryError("未识别查询结果标记，已停止。")
    try:
        table = json.loads(payload[1]) if isinstance(payload[1], str) else payload[1]
        rows = table["rows"]
        if not isinstance(rows, list):
            raise ValueError
    except TypeError, ValueError, KeyError:
        raise QueryError("未识别场地表，请检查平台返回格式。") from None
    found = {}
    recognized = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        slot = normalize_slot(row.get("timemc"), row.get("endtimemc"))
        # A time label alone is not a court table. Occupied rows are valid, but
        # require at least one supported court column even when none are bookable.
        if not slot or not any(f"c{i}" in row for i in range(1, 9)):
            continue
        recognized += 1
        found.setdefault(slot, set()).update(i for i in range(1, 9) if row.get(f"c{i}") == "i")
    if rows and not recognized:
        raise QueryError("没有识别到支持的场地列和时段，已停止。")
    return found


class LiveProvider:
    """固定 HTTP 场馆接口。不跟随跳转，不自动重试 POST；回执只接受明确的布尔值。"""

    def __init__(self, plan, key, settings):
        self.key = key
        self.date = plan["date"]
        self.hall = plan["hall"]
        self.timeout = settings["timeout"]
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update(
            {
                "Accept": "application/json",
                "X-Requested-With": "XMLHttpRequest",
                "Cache-Control": "no-store, no-cache",
                "Pragma": "no-cache",
            }
        )

    def query(self):
        params = {
            "datatype": "viewchangdi4weixinv",
            "pagesize": 0,
            "pagenum": 0,
            "searchparam": f"orderdate={self.date}|lxbh={self.hall}",
            "wxkey": self.key,
        }
        try:
            with self.session.get(
                ROOT + "/GetForm.aspx", params=params, timeout=self.timeout, allow_redirects=False
            ) as response:
                if 300 <= response.status_code < 400:
                    raise QueryError("场馆 HTTP 接口要求跳转，已停止。请用微信官方入口核实。")
                if response.status_code == 429:
                    raise QueryError("平台要求降低访问频率，本次查询已停止。")
                if response.status_code in (401, 403):
                    raise QueryError("平台未授权，请检查凭据和平台权限。")
                if response.status_code >= 500:
                    raise QueryError(TEMPORARY, True)
                if response.status_code != 200:
                    raise QueryError("平台没有返回可用数据，请检查服务地址。")
                return parse_availability(response.json())
        except requests.Timeout, requests.ConnectionError:
            raise QueryError(TEMPORARY, True) from None
        except ValueError, requests.RequestException:
            raise QueryError("未读到场地数据，请检查网络，或在微信重新登录场馆后复制链接。") from None

    def submit(self, slot, court):
        payload = {"datestring": self.date, "cdstring": f"{self.hall}:{court},{slot};", "paytype": "M"}
        form = {
            "searchparam": json.dumps(payload, separators=(",", ":")),
            "wxkey": self.key,
            "classname": "saasbllclass.CommonFuntion",
            "funname": "MemberOrderfromWx",
        }
        ref = ROOT + "/weixinordernewv7.aspx?" + urlencode({"lxbh": self.hall, "orderdate": self.date})
        try:
            with self.session.post(
                ROOT + "/HomefuntionV2json.aspx",
                data=form,
                headers={"Origin": ROOT, "Referer": ref},
                timeout=self.timeout,
                allow_redirects=False,
            ) as resp:
                if resp.status_code != 200:
                    return "unknown"
                value = resp.json()
                if isinstance(value, list) and value:
                    if value[0] is True:
                        return "ok"
                    if value[0] is False:
                        return "no"
        except requests.RequestException, ValueError:
            pass
        return "unknown"

    def close(self):
        self.key = ""
        self.session.close()


class DemoProvider:
    """固定场景，不创建 requests.Session。"""

    def __init__(self, plan, *_):
        self.scene = plan["scenario"]
        self.priority = plan["priority"]
        self.slots = list(plan["order"])
        self.queries = 0

    def query(self):
        self.queries += 1
        if self.scene == "invalid":
            raise QueryError("演练：凭据已失效。")
        if self.scene == "flaky" and self.queries == 1:
            raise QueryError(TEMPORARY, True)
        if self.scene == "no_stock" or (self.scene == "delayed" and self.queries < 4):
            return {s: set(self.priority) for s in SLOTS if s not in self.slots}
        available = self.priority[:1] if self.scene == "partial" else self.priority
        return {s: set(available) for s in self.slots}

    def submit(self, slot, court):
        return {"unknown": "unknown", "reject": "no"}.get(self.scene, "ok")

    def close(self):
        pass


def provider(plan, key, settings):
    return DemoProvider(plan) if plan["mode"] == "demo" else LiveProvider(plan, key, settings)


class Feed:
    """同一会话 / 场馆 / 目标日共享短时快照。网络访问不持有任务锁。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.at = 0.0
        self.value = None
        self.failure = None
        self.references = 0

    def fetch(self, client, interval, cancelled):
        with self.lock:
            if cancelled():
                return None  # 未查询，不等同于已查到空场地表。
            if time.monotonic() - self.at >= interval or (self.value is None and self.failure is None):
                self.failure = None
                self.value = None
                try:
                    self.value = client.query()
                except QueryError as error:
                    self.failure = (str(error), error.retry)
                self.at = time.monotonic()
            if self.failure:
                raise QueryError(*self.failure)
            return self.value


def validate_key(client):
    try:
        table = client.query()
        if not table:
            raise Problem("平台未返回可识别的时段，暂不能确认凭据有效。请稍后只读检查。", 422)
        return len(table)
    except QueryError as error:
        raise Problem(
            str(error) if not error.retry else "查询超时或暂不可用，不能据此判断凭据失效。", 422
        ) from None
    finally:
        client.close()
