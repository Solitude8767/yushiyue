"""Explicit, short-lived handoff from a venue link to a booking. No key in the response."""

from __future__ import annotations

import math
import secrets
import threading
import time
from datetime import timedelta

from .clipboard import BUSY, ClipboardBusy
from .model import HALLS, Problem, check, check_http, enum, now, obj, venue_link

EXPIRED = "本次接收已结束。请重新复制预约链接。"
WAIT_SECONDS = 120
LIFE_SECONDS = 30 * 60


def tomorrow():
    return (now().date() + timedelta(days=1)).isoformat()


class LinkInbox:
    """Exactly one active handoff per local desktop. An opaque ID is scoped to this instance."""

    def __init__(self, source=None, *, wait=WAIT_SECONDS, life=LIFE_SECONDS, interval=0.20):
        self.source = source
        self.wait = wait
        self.life = life
        self.interval = interval
        self.lock = threading.RLock()
        self.timer = None
        self.thread = None
        self.stop = threading.Event()
        self.closed = False
        self._clear()

    def _clear(self):
        if self.timer:
            self.timer.cancel()
        self.stop.set()
        self.timer = None
        self.ticket = ""
        self.link = None
        self.state = ""
        self.reason = ""
        self.review = None
        self.keep = False
        self.deadline = self.until = 0

    def _time_left(self):
        return min(self.until - time.monotonic(), self.deadline - time.time())

    def _is_current(self, ticket):
        if not self.ticket or ticket != self.ticket:
            return False
        if self._time_left() <= 0:
            self._clear()
            return False
        return True

    def _require(self, ticket):
        check(self._is_current(ticket), EXPIRED, 410)

    def _expire(self, ticket, stop):
        with self.lock:
            if ticket == self.ticket and self.stop is stop:
                self._clear()

    def _arm(self, seconds):
        if self.timer:
            self.timer.cancel()
        self.stop.set()
        self.stop = threading.Event()
        self.until = time.monotonic() + seconds
        self.deadline = time.time() + seconds
        self.timer = threading.Timer(seconds, self._expire, args=(self.ticket, self.stop))
        self.timer.daemon = True
        self.timer.start()

    def _summary(self):
        if self.review and self.review["date"] != tomorrow():
            self.review = None
            self.keep = False
            self.state = "ready"
            self.reason = "日期已经变化，请重新只读检查。"
        return {
            "ticket": self.ticket,
            "state": self.state,
            "remaining": max(0, math.ceil(self._time_left())),
            "reason": self.reason,
            "hall": self.link.hall if self.link else "",
            "date": self.link.day if self.link else "",
            "order_page": self.link.order_page if self.link else False,
            "verified": self.review,
            "keep": self.keep,
        }

    def status(self, ticket):
        with self.lock:
            self._require(ticket)
            return self._summary()

    def _read(self, seq, stopped, ticket=None):
        deadline = time.time() + 2
        for _ in range(8):
            # A suspend may occur after reading the counter or between busy retries.
            # Validate the transfer again BEFORE every attempt to open the clipboard.
            if ticket is not None:
                with self.lock:
                    self._require(ticket)
            check(not stopped.is_set() and time.time() < deadline, EXPIRED, 410)
            try:
                return self.source.receive(seq)
            except ClipboardBusy:
                if stopped.wait(0.06):
                    break
        raise Problem(BUSY, 409)

    def begin(self, data):
        action = enum(obj(data).get("action"), ("next", "current", "paste"), "链接接收方式")
        check(data.get("confirm_import") is True, "请主动选择一次链接接收。")
        with self.lock:
            check(not self.closed, "程序正在退出。", 409)
            if self.ticket:
                check(not self._is_current(self.ticket), "请先取消或清除上次接收。", 409)
            if action != "paste":
                check(self.source is not None, "仅 Windows 桌面端可接收剪贴板，请手动粘贴。", 409)
                seq = self.source.sequence()
            if action == "paste":
                received = venue_link(data.get("link"))
            elif action == "current":
                received = self._read(seq, threading.Event())
            self.ticket = secrets.token_hex(16)
            if action == "next":
                self.state = "waiting"
                self._arm(self.wait)
                self.thread = threading.Thread(
                    target=self._once,
                    args=(self.ticket, seq, self.stop),
                    name="YuOneCopy",
                    daemon=True,
                )
                self.thread.start()
            else:
                self._ready(received)
            return self._summary()

    def _ready(self, link):
        self.link = link
        self.state = "ready"
        self.reason = ""
        self._arm(self.life)

    def _once(self, ticket, initial, stopped):
        """Wait on the change counter only. First change, including a non-link, ends the import."""
        error = ""
        try:
            while not stopped.wait(self.interval):
                with self.lock:
                    if not self._is_current(ticket):
                        return
                seq = self.source.sequence()
                if seq == initial:
                    continue
                result = self._read(seq, stopped, ticket)
                with self.lock:
                    if self._is_current(ticket):
                        self._ready(result)
                return
        except Problem as e:
            error = str(e)
        except Exception:
            error = "未能接收链接，请重新复制或手动粘贴。"
        if error:
            with self.lock:
                if self._is_current(ticket):
                    self.reason, self.state = error, "error"

    def forget(self, ticket):
        with self.lock:
            if self.ticket and self.ticket == ticket:
                self._clear()

    def reset(self):
        # The authenticated local UI has been reloaded. Never restore an old key.
        with self.lock:
            self._clear()

    def retain(self, ticket, value):
        check(type(value) is bool, "请明确选择是否复用。")
        with self.lock:
            self._require(ticket)
            check(self.link and (self.review or not value), "只读检查通过后才可以复用。", 409)
            self.keep = value
            return self._summary()

    def verify(self, ticket, data, check_key):
        hall = enum(obj(data).get("hall"), HALLS, "场馆")
        check(data.get("confirm_live") is True, "请确认只读检查。")
        check_http(data)
        check(not data.get("wxkey"), "不能同时选择链接和其他凭据。")
        with self.lock:
            self._require(ticket)
            check(self.link and self.state != "checking", "请先完成接收或等待检查结束。", 409)
            self.state, self.review, self.reason = "checking", None, ""
            key = self.link.key
        try:
            report = check_key(
                {"hall": hall, "wxkey": key, "confirm_live": True, "confirm_http": data["confirm_http"]}
            )
        except Exception:
            with self.lock:
                if self._is_current(ticket):
                    self.state, self.keep = "ready", False
                    self.reason = "检查未通过。请确认网络或重新获取链接。"
            raise
        with self.lock:
            self._require(ticket)
            # Only engine-controlled values, not arbitrary provider fields.
            self.review = {k: report[k] for k in ("hall", "date", "slots")}
            self.state = "verified"
            return {"message": report["message"], "intake": self._summary()}

    def book(self, ticket, data, create):
        check(
            obj(data).get("mode") == "live" and data.get("confirm_live") is True,
            "正式预约需要再次确认。",
        )
        check_http(data)
        check(not data.get("wxkey"), "不能同时选择链接和其他凭据。")
        with self.lock:
            self._require(ticket)
            check(
                self.state == "verified"
                and self.review
                and self.review["hall"] == data.get("hall")
                and self.review["date"] == tomorrow(),
                "请先对当前场馆进行只读检查。",
                409,
            )
            # The engine whitelists configuration; no receipt ID or key is persisted.
            payload = {k: v for k, v in data.items() if k != "link_ticket"}
            payload["wxkey"] = self.link.key
            result = create(payload)
            if not self.keep:
                self._clear()
            return result

    def close(self):
        with self.lock:
            self.closed = True
            self._clear()
        if self.thread:
            self.thread.join(1)
