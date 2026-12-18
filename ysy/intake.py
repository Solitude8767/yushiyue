"""Explicit, short-lived handoff from a venue link to a booking. No key in the response."""

from __future__ import annotations

import math
import secrets
import threading
import time
from datetime import timedelta

from .clipboard import BUSY, ClipboardBusy
from .model import HALLS, Problem, VenueLink, check, check_http, enum, now, obj, venue_link, wxkey

EXPIRED = "本次接收已结束。请重新复制预约链接。"
WAIT_SECONDS = 120
LIFE_SECONDS = 30 * 60


def tomorrow():
    return (now().date() + timedelta(days=1)).isoformat()


class LinkInbox:
    """Exactly one active handoff per local desktop. An opaque ID is scoped to this instance."""

    def __init__(self, source=None, *, vault=None, wait=WAIT_SECONDS, life=LIFE_SECONDS, interval=0.20):
        self.vault = vault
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
        self.bound_id = None
        self.recalled = False
        self.manual = False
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
            "recalled": self.recalled,
            "manual": self.manual,
            "remembered": bool(self.bound_id),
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
        action = enum(obj(data).get("action"), ("next", "current", "paste", "manual"), "链接接收方式")
        check(data.get("confirm_import") is True, "请主动选择一次链接接收。")
        with self.lock:
            check(not self.closed, "程序正在退出。", 409)
            if self.ticket:
                check(not self._is_current(self.ticket), "请先取消或清除上次接收。", 409)
            if action in ("next", "current"):
                check(self.source is not None, "仅 Windows 桌面端可接收剪贴板，请手动粘贴。", 409)
                seq = self.source.sequence()
            if action == "paste":
                received = venue_link(data.get("link"))
            elif action == "manual":
                text = data.get("link")
                is_url = isinstance(text, str) and "://" in text
                received = venue_link(text) if is_url else VenueLink(wxkey(text))
                self.manual = not is_url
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

    def _ready(self, link, *, cap=None):
        self.link = link
        self.state = "ready"
        self.reason = ""
        self._arm(self.life if cap is None else min(self.life, cap))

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
        # A page reload never restores a prior session, even with an opt-in slot.
        with self.lock:
            self._clear()

    def retain(self, ticket, value):
        check(type(value) is bool, "请明确选择是否复用。")
        with self.lock:
            self._require(ticket)
            check(self.link and (self.review or not value), "只读检查通过后才可以复用。", 409)
            self.keep = value
            return self._summary()

    def saved_status(self):
        with self.lock:
            return self.vault.status() if self.vault is not None else {"state": "disabled"}

    def _require_vault(self):
        check(not self.closed, "程序正在退出。", 409)
        check(self.vault is not None, "此功能仅在 Windows 桌面版提供。", 409)
        return self.vault

    def remember(self, data):
        check(obj(data).get("confirm_save") is True, "请先确认仅在本机保存。")
        check(
            set(data) <= {"ticket", "hall", "days", "replace_id", "confirm_save"},
            "只允许保存本次通过检查的密钥。",
        )
        with self.lock:
            slot = self._require_vault()
            self._require(data.get("ticket"))
            check(
                self.state == "verified"
                and self.link
                and self.review
                and self.review["hall"] == data.get("hall")
                and self.review["date"] == tomorrow(),
                "请先完成当前场馆的只读检查。",
                409,
            )
            check(not self.bound_id and not self.recalled, "已保存的密钥不能通过复用续期。", 409)
            status = slot.save(self.link.key, data.get("days"), data.get("replace_id"))
            self.bound_id = status["id"]
            return {"saved": status, "intake": self._summary()}

    def forget_saved(self, data):
        check(obj(data).get("confirm_forget") is True, "请明确确认忘记本机保存。")
        check(set(data) <= {"saved_id", "confirm_forget"}, "请确认删除的是本机记录。")
        with self.lock:
            slot = self._require_vault()
            status = slot.erase(data.get("saved_id"))
            invalidated = bool(self.bound_id or self.recalled)
            if invalidated:
                self._clear()
            return {"saved": status, "cleared": invalidated}

    def recall(self, data, check_key):
        """Restore only our own opt-in record. Never use the clipboard as a fallback."""
        hall = enum(obj(data).get("hall"), HALLS, "场馆")
        check(data.get("confirm_recall") is True, "请主动选择一键取钥。")
        check(data.get("confirm_live") is True, "请确认只读检查。")
        check_http(data)
        check(
            set(data) <= {"hall", "confirm_recall", "confirm_http", "confirm_live", "saved_id"},
            "一键取钥仅可使用本机上次保存的密钥。",
        )
        with self.lock:
            slot = self._require_vault()
            if self.ticket:
                check(not self._is_current(self.ticket), "请先清除当前导入。", 409)
            key, remaining = slot.recall(data.get("saved_id"))
            ticket = self.ticket = secrets.token_hex(16)
            self.bound_id = data["saved_id"]
            self.recalled = True
            # Do not restore the previous date, hall, keep setting or verified state.
            self._ready(VenueLink(key), cap=remaining)
        try:
            return self.verify(
                ticket, {"hall": hall, "confirm_live": True, "confirm_http": True}, check_key
            )
        except Exception:
            # A failed recheck never leaves a usable ticket. Network errors do not
            # prove that the original credential was revoked by the venue.
            self.forget(ticket)
            raise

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
            if report.get("hall") != hall or report.get("date") != tomorrow():
                self.state, self.keep = "ready", False
                raise Problem("检查期间日期或场馆已变化，请重新只读检查。", 409)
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
