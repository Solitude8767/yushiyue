"""业务参数、时区及可保存的字段。所有外部输入只按白名单读取。"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

CN = timezone(timedelta(hours=8))
HALLS = {"A": "副馆 A", "Y": "主馆 Y", "G": "古镇口 G"}
SLOTS = ["8:00-8:30", "8:30-9:00", "9:00-9:30", "9:30-10:00"] + [
    f"{i}:00-{i + 1}:00" for i in range(10, 21)
]
SCENARIOS = {
    "normal": "正常预约",
    "delayed": "目标稍后开放",
    "partial": "仅一块可用",
    "reject": "全部明确拒绝",
    "no_stock": "持续无场",
    "flaky": "首次查询超时",
    "unknown": "提交回执丢失",
    "invalid": "凭据失效",
}
STATUS = {
    "waiting": "等待启动",
    "querying": "查询中",
    "submitting": "提交中",
    "stopping": "停止中",
    "success": "预约成功",
    "partial": "部分成功",
    "unknown": "待核对",
    "failed": "预约失败",
    "empty": "目标无场",
    "stopped": "已停止",
    "interrupted": "执行中断",
}
ACTIVE = frozenset(("waiting", "querying", "submitting", "stopping"))
DEFAULT = {
    "priorities": {"A": [1, 2, 3, 4, 5, 6, 7], "Y": [4, 5], "G": [2, 3, 4, 5, 6, 7, 8, 1]},
    "timeout": 6,
    "interval": 2,
    "max_wait": 30,
    "notify": True,
    "theme": "light",
    "default_template": "",
}
HOST = "26501.koksoft.com"


class Problem(Exception):
    """只允许面向用户的固定错误提示，不包含原输入。"""

    def __init__(self, message, code=400):
        self.code = code
        super().__init__(message)


def now():
    return datetime.now(CN)


def stamp():
    return now().isoformat(timespec="seconds")


def check(condition, message, code=400):
    if not condition:
        raise Problem(message, code)


def obj(x):
    check(type(x) is dict, "需要有效的对象参数。")
    return x


def number(value, lo, hi, name):
    check(type(value) is int and lo <= value <= hi, f"{name}必须是 {lo}–{hi} 范围内的整数。")
    return value


def enum(value, choices, name):
    check(type(value) is str and value in choices, f"请检查{name}。")
    return value


def courts(values):
    check(type(values) is list and 1 <= len(values) <= 32, "请至少选择一块场地。")
    return list(dict.fromkeys(number(i, 1, 8, "场地编号") for i in values))


def options(data):
    data = obj(data)
    priorities = obj(data.get("priorities"))
    check(type(data.get("notify")) is bool, "请检查通知设置。")
    template = data.get("default_template", "")
    check(
        type(template) is str and (not template or re.fullmatch("[0-9a-f]{12}", template)),
        "常用方案编号无效。",
    )
    return {
        "priorities": {h: courts(priorities.get(h)) for h in HALLS},
        "timeout": number(data.get("timeout"), 2, 30, "请求超时秒数"),
        "interval": number(data.get("interval"), 1, 60, "查询间隔秒数"),
        "max_wait": number(data.get("max_wait"), 5, 600, "最长等待秒数"),
        "notify": data.get("notify"),
        "theme": enum(data.get("theme"), ("light", "dark"), "主题"),
        "default_template": template,
    }


def wxkey(raw):
    check(type(raw) is str and 0 < len(raw.strip()) <= 8192, "请输入 wxkey 或完整预约链接。")
    raw = raw.strip()
    try:
        is_link = "://" in raw
        if is_link:
            url = urlsplit(raw)
            check(
                url.scheme in ("https", "http") and url.hostname == HOST,
                "请粘贴原预约平台的有效链接，或直接输入 wxkey。",
            )
            raw = url.query
        if is_link or raw.startswith("?") or "wxkey=" in raw:
            values = parse_qs(raw.lstrip("?"), keep_blank_values=True).get("wxkey", [])
            check(len(values) == 1, "链接中应有且仅有一个 wxkey。")
            raw = values[0].strip()
    except ValueError:
        raise Problem("预约链接格式有误。") from None
    check(
        re.fullmatch(r"[A-Za-z0-9._~+/=%:-]{1,2048}", raw), "请检查 wxkey，不能包含空格或其他链接参数。"
    )
    return raw


def clock(value):
    check(
        type(value) is str and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value),
        "请填写有效的启动时刻。",
    )
    return value


def selection(payload, settings):
    obj(payload)
    hall = enum(payload.get("hall"), HALLS, "场馆")
    priority = courts(payload.get("priority", settings["priorities"][hall]))
    raw = obj(payload.get("order"))
    check(raw and all(k in SLOTS for k in raw), "请至少选择一个有效时段。")
    order = {slot: number(raw[slot], 1, len(priority), "每时段数量") for slot in SLOTS if slot in raw}
    policy = enum(payload.get("policy", "allow"), ("allow", "enough"), "数量策略")
    return {"hall": hall, "priority": priority, "order": order, "policy": policy}


def template(data, settings):
    result = selection(data, settings)
    name = data.get("name")
    check(
        type(name) is str
        and re.fullmatch(r"[\w ·（）()-]{1,24}", name.strip())
        and not re.search("wxkey", name, re.I),
        "方案名限 1–24 个字，请勿包含链接或凭据。",
    )
    return {**result, "name": name.strip(), "clock": clock(data.get("clock", "08:00"))}


def plan(payload, settings, current=None):
    """目标日与执行日明确分开；逾期从不自动转成立即执行。"""
    result = selection(payload, settings)
    current = current or now()
    mode = enum(payload.get("mode"), ("demo", "live"), "运行模式")
    instant = payload.get("instant", False)
    check(type(instant) is bool, "请检查执行方式。")
    try:
        target = date.fromisoformat(payload.get("date", ""))
    except TypeError, ValueError:
        raise Problem("请选择目标预约日期。") from None
    check(
        current.date() < target <= current.date() + timedelta(days=90),
        "预约日期必须为北京时间明天起的 90 天内。",
    )
    start = datetime.combine(
        target - timedelta(days=1), time.fromisoformat(clock(payload.get("clock", "08:00"))), CN
    )
    if instant:
        check(target == current.date() + timedelta(days=1), "立即执行仅支持预约明天的场地。")
        start = current
    else:
        check(start > current, "启动时间已过。请改期，或明确选择「立即执行」。")
    scene = enum(payload.get("scenario", "normal"), SCENARIOS, "演练场景") if mode == "demo" else ""
    if mode == "live":
        check(payload.get("confirm_live") is True, "正式预约需要再次确认。")
    return {
        **result,
        "date": target.isoformat(),
        "runtime": start.isoformat(timespec="seconds"),
        "mode": mode,
        "scenario": scene,
        "instant": instant,
    }
