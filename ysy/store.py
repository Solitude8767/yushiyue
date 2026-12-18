"""单进程 SQLite 工作区。任务、事件、方案和设置；不接收凭据。"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path

from .model import ACTIVE, DEFAULT, TIMING_LIMITS, check, now, number, obj, options, stamp, template


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _compatible_settings(value):
    """Keep a rounded-up seconds field for 7.0–7.2; never use it for new tasks."""
    return {**value, "interval": (value["interval_ms"] + 999) // 1000}


def _read_settings(data):
    """Only disk and backup input may contain the legacy whole-seconds field."""
    values = dict(obj(data))
    seconds = None
    if "interval" in values:
        seconds = number(values.pop("interval"), 1, 60, "旧版轮询间隔秒数")
        values.setdefault("interval_ms", seconds * 1000)
    clean = options(values)
    if seconds is not None:
        check(
            _compatible_settings(clean)["interval"] == seconds,
            "配置中的秒与毫秒字段不匹配，请重新导出配置。",
        )
    return clean


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(exist_ok=True, parents=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "yushiyue.sqlite3", check_same_thread=False, timeout=6)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA secure_delete=ON")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        check(version in (0, 1), "此数据由更新版本创建。请升级客户端。")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, state TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS prefs(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS templates(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(
            seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, job TEXT, text TEXT);
        CREATE INDEX IF NOT EXISTS event_jobs ON events(job,seq);
        PRAGMA user_version=1;
        """)
        self.revision = 0

    def close(self):
        with self.lock:
            self.db.close()

    def _event(self, text, job=""):
        seq = self.db.execute(
            "INSERT INTO events(ts,job,text) VALUES(?,?,?)", (stamp(), job, text)
        ).lastrowid
        if seq % 64 == 0:
            self.db.execute("DELETE FROM events WHERE seq<=?", (seq - 5000,))

    def log(self, message, job=""):
        with self.lock, self.db:
            self._event(message, job)
            self.revision += 1

    def logs(self, after=0, job=None, limit=200):
        with self.lock:
            where = "seq>?"
            args = [after]
            if job is not None:
                where += " AND job=?"
                args.append(job)
            direction = "ASC" if after else "DESC"
            rows = self.db.execute(
                "SELECT seq,ts,job,text FROM events WHERE "
                + where
                + " ORDER BY seq "
                + direction
                + " LIMIT ?",
                (*args, limit),
            ).fetchall()
            if not after:
                rows.reverse()
            return [dict(seq=i, ts=ts, job=j, text=msg) for i, ts, j, msg in rows]

    def clear_logs(self):
        with self.lock, self.db:
            self.db.execute("DELETE FROM events")
            self._event("本地日志已清空。")
            self.revision += 1

    def _put(self, j):
        self.db.execute(
            """INSERT INTO jobs VALUES(?,?,?)
        ON CONFLICT(id) DO UPDATE SET state=excluded.state,body=excluded.body""",
            (j["id"], j["status"], encode(j)),
        )

    def save(self, jobs, message=""):
        with self.lock, self.db:
            for j in jobs:
                self._put(j)
                if message:
                    self._event(message, j["id"])
            self.revision += 1

    def jobs(self, active=False):
        sql = "SELECT body FROM jobs"
        if active:
            sql += " WHERE state IN (" + ",".join("?" for _ in ACTIVE) + ",'unknown')"
        with self.lock:
            return [
                json.loads(r[0])
                for r in self.db.execute(sql + " ORDER BY rowid DESC", tuple(ACTIVE) if active else ())
            ]

    def batch_ids(self, key):
        with self.lock:
            return [
                r[0]
                for r in self.db.execute(
                    "SELECT id FROM jobs WHERE json_extract(body,'$.batch')=? ORDER BY rowid", (key,)
                )
            ]

    def get(self, key):
        with self.lock:
            row = self.db.execute("SELECT body FROM jobs WHERE id=?", (key,)).fetchone()
            check(row, "任务不存在。", 404)
            return json.loads(row[0])

    def clear_history(self, mode):
        with self.lock, self.db:
            # 未来的已确认场次仍承担防重提醒；清理历史不能无意绕过这一点。
            today = now().date().isoformat()
            keys = [
                (j["id"],)
                for j in self.jobs()
                if j["mode"] == mode
                and j["status"] not in ACTIVE
                and j["status"] != "unknown"
                and not (mode == "live" and j["success"] and j["date"] >= today)
            ]
            self.db.executemany("DELETE FROM jobs WHERE id=?", keys)
            self.db.executemany("DELETE FROM events WHERE job=?", keys)
            self._event(f"已清除 {len(keys)} 条结束记录。保留活动、待核对和日期未过的已确认正式记录。")
            self.revision += 1
            return len(keys)

    def preferences(self):
        with self.lock:
            row = self.db.execute("SELECT body FROM prefs WHERE id=1").fetchone()
            return _read_settings(json.loads(row[0])) if row else options(DEFAULT)

    def _set(self, data):
        self.db.execute(
            "INSERT OR REPLACE INTO prefs VALUES(1,?)", (encode(_compatible_settings(data)),)
        )

    def settings(self, data):
        value = options(data)
        with self.lock, self.db:
            if value["default_template"]:
                check(
                    value["default_template"] in [x["id"] for x in self.templates()], "默认方案不存在。"
                )
            self._set(value)
            self.revision += 1
        return value

    def templates(self):
        with self.lock:
            return [
                dict(json.loads(body), id=key)
                for key, body in self.db.execute("SELECT id,body FROM templates ORDER BY rowid DESC")
            ]

    def save_template(self, data):
        with self.lock, self.db:
            value = template(data, self.preferences())
            existing = self.templates()
            key = data.get("id", "")
            check(not key or key in [i["id"] for i in existing], "方案已被删除。", 404)
            check(key or len(existing) < 50, "最多保存 50 个常用方案。")
            check(
                not any(i["name"] == value["name"] and i["id"] != key for i in existing),
                "已有同名方案，请换一个名称。",
            )
            key = key or uuid.uuid4().hex[:12]
            self.db.execute("INSERT OR REPLACE INTO templates VALUES(?,?)", (key, encode(value)))
            self.revision += 1
            return dict(value, id=key)

    def delete_template(self, key):
        with self.lock, self.db:
            check(
                self.db.execute("DELETE FROM templates WHERE id=?", (key,)).rowcount, "方案不存在。", 404
            )
            prefs = self.preferences()
            if prefs["default_template"] == key:
                self._set({**prefs, "default_template": ""})
            self.revision += 1

    def backup(self):
        with self.lock:
            return {
                "format": "ys-1",
                "settings": _compatible_settings(self.preferences()),
                "templates": self.templates(),
            }

    def import_legacy(self, data):
        """只迁移旧版白名单字段，保留新版方案与显示设置。"""
        import math

        from .model import HALLS, courts

        check(obj(data).get("version") == 1, "不支持的旧版配置。")
        old = obj(data.get("advanced"))
        halls = obj(old.get("by_hall"))
        with self.lock:
            new = self.preferences()
            for h in HALLS:
                value = obj(halls.get(h))
                selected = courts(value.get("selected_places"))
                ordered = courts(value.get("priority") or selected)
                new["priorities"][h] = list(
                    dict.fromkeys([x for x in ordered if x in selected] + selected)
                )
            # v6 already uses milliseconds; retain sub-second precision.
            for oldname, key in [
                ("request_timeout", "timeout"),
                ("poll_interval_ms", "interval_ms"),
                ("max_wait_available_seconds", "max_wait"),
            ]:
                lo, hi = TIMING_LIMITS[key]
                x = old.get(oldname)
                check(type(x) in (int, float) and 0 < x <= 10000000, "旧版运行参数无效。")
                new[key] = min(hi, max(lo, math.ceil(x)))
            return self.settings(new)

    def restore(self, data):
        import re

        obj(data)
        check(data.get("format") == "ys-1", "请选择羽时约 v7 导出的配置文件。")
        settings = _read_settings(data.get("settings"))
        items = data.get("templates")
        check(type(items) is list and len(items) <= 50, "方案列表格式有误。")
        clean = {}
        names = set()
        for row in items:
            key = obj(row).get("id", "")
            check(
                type(key) is str and re.fullmatch("[0-9a-f]{12}", key) and key not in clean,
                "方案编号无效或重复。",
            )
            clean[key] = template(row, settings)
            check(clean[key]["name"] not in names, "方案名称重复。")
            names.add(clean[key]["name"])
        check(
            not settings["default_template"] or settings["default_template"] in clean, "默认方案不存在。"
        )
        with self.lock, self.db:
            self.db.execute("DELETE FROM templates")
            for key, val in reversed(list(clean.items())):
                self.db.execute("INSERT INTO templates VALUES(?,?)", (key, encode(val)))
            self._set(settings)
            self._event("设置和方案已从本地备份恢复。")
            self.revision += 1
