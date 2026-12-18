"""一批一工作线程，共享查询；各时段独立停止和结算。提交前先落库。"""

from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .model import ACTIVE, HALLS, STATUS, check, check_http, enum, now, obj, plan, stamp, wxkey
from .provider import Feed, QueryError, provider, validate_key


def token():
    return uuid.uuid4().hex[:12]


def make_jobs(cfg, batch):
    base = {k: v for k, v in cfg.items() if k != "order"}
    return [
        dict(
            base,
            id=token(),
            batch=batch,
            slot=slot,
            need=qty,
            created=stamp(),
            updated=stamp(),
            status="waiting",
            note="等待预约任务启动。",
            success=[],
            attempts=[],
            queries=0,
        )
        for slot, qty in cfg["order"].items()
    ]


def terminal(job, state, note):
    if job["attempts"] and job["attempts"][-1]["result"] in ("pending", "unknown"):
        job["attempts"][-1]["result"] = "unknown"
        return "unknown", "没有可靠回执，已暂停该时段。请核对订单后再操作。"
    if len(job["success"]) >= job["need"]:
        return "success", "已达到目标数量。"
    if job["success"]:
        return "partial", note
    return state, note


@dataclass
class Batch:
    jobs: list
    client: object = field(repr=False)
    feedkey: tuple = field(repr=False)
    feed: Feed = field(repr=False)
    settings: dict
    wake: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


class Engine:
    def __init__(self, store, make_client=provider, notify=None, demo_timing=(0.65, 4.5)):
        self.store = store
        self.make_client = make_client
        self.notify = notify
        self.lock = threading.RLock()
        self.batches = {}
        self.feeds = {}
        self.closing = False
        self.demo_timing = demo_timing
        self.check_lock = threading.Lock()
        self.recover()

    def recover(self):
        for j in self.store.jobs(active=True):
            if j["status"] not in ACTIVE:
                continue
            self._finish(j, "interrupted", "上次退出时未结束，未自动恢复提交。")
        self.store.log("本地任务服务就绪。")

    def _set(self, j, state, message):
        if j["status"] == state and message == j["note"]:
            return
        j.update(status=state, note=message, updated=stamp())
        self.store.save([j], message)

    def _finish(self, j, state, note):
        self._set(j, *terminal(j, state, note))

    def check_key(self, data):
        hall = enum(obj(data).get("hall"), HALLS, "场馆")
        key = wxkey(data.get("wxkey"))
        check(data.get("confirm_live") is True, "请确认使用正式平台进行只读验证。")
        check_http(data)
        cfg = {"mode": "live", "hall": hall, "date": (now().date() + timedelta(days=1)).isoformat()}
        check(self.check_lock.acquire(False), "已有凭据检查在进行。", 409)
        try:
            count = validate_key(self.make_client(cfg, key, self.store.preferences()))
        finally:
            self.check_lock.release()
        return {
            "message": f"已读取{HALLS[hall]}明天的 {count} 个时段。只读检查不代表已预约或将来仍有效。",
            "hall": hall,
            "date": cfg["date"],
            "slots": count,
        }

    def create(self, payload):
        settings = self.store.preferences()
        cfg = plan(payload, settings)
        key = wxkey(payload.get("wxkey")) if cfg["mode"] == "live" else ""
        request_id = payload.get("request_id", "")
        check(
            type(request_id) is str and (not request_id or re.fullmatch("[a-f0-9]{32}", request_id)),
            "请求编号无效。",
        )
        batch = request_id or token()
        jobs = make_jobs(cfg, batch)
        # 内存内会话区分，仅用于并发去重；不写入数据库。
        identity = hash(key) if key else "demo"
        scope = (cfg["mode"], cfg["hall"], cfg["date"])
        feedkey = (*scope, identity if key else batch)
        with self.lock:
            check(not self.closing, "正在退出，不再接收任务。", 409)
            if request_id:
                saved = self.store.batch_ids(request_id)
                if saved:
                    return {"batch": request_id, "ids": saved, "reused": True}
            check(len(self.batches) < 8, "同时执行批次过多，请先结束已有任务。", 409)
            if key and payload.get("confirm_repeat") is not True:
                for prev in self.store.jobs():
                    if (
                        (prev["mode"], prev["hall"], prev["date"]) == scope
                        and prev["slot"] in cfg["order"]
                        and prev["success"]
                    ):
                        check(False, "该时段已有已确认场地。请核对历史记录后再明确确认追加。", 409)
            for j in self.store.jobs(active=True):
                if (j["mode"], j["hall"], j["date"]) != scope or j["slot"] not in cfg["order"]:
                    continue
                if j["status"] == "unknown":
                    check(False, "该场馆时段有待核对记录，请先在任务详情核对。", 409)
                active_batch = self.batches.get(j["batch"])
                if not active_batch or not key or active_batch.feedkey == feedkey:
                    check(False, "同一场馆、日期和时段已有活动任务，请勿重复启动。", 409)
            client = self.make_client(cfg, key, settings)
            feed = self.feeds.setdefault(feedkey, Feed())
            feed.references += 1
            b = Batch(jobs, client, feedkey, feed, settings)
            b.thread = threading.Thread(
                target=self._worker, args=(batch, b), name="slot-" + batch, daemon=True
            )
            self.batches[batch] = b
            try:
                self.store.save(jobs, "已创建预约任务。")
                b.thread.start()
            except Exception:
                self._release(batch, b)
                for j in jobs:
                    self._finish(j, "failed", "无法启动任务。")
                raise
            return {"batch": batch, "ids": [j["id"] for j in jobs]}

    def _release(self, bid, b):
        self.batches.pop(bid, None)
        b.feed.references -= 1
        if b.feed.references == 0:
            self.feeds.pop(b.feedkey, None)
        try:
            b.client.close()
        except Exception:
            pass

    def stop(self, key, by_batch=False):
        changed = 0
        with self.lock:
            for bid, b in self.batches.items():
                for j in b.jobs:
                    if (bid if by_batch else j["id"]) != key or j["status"] not in ACTIVE:
                        continue
                    self._set(j, "stopping", "已请求停止；若已有提交，将先处理回执。")
                    changed += 1
                    b.wake.set()
        check(changed, "任务已结束或不存在。", 409)
        return changed

    def reconcile(self, key, confirmed):
        check(type(confirmed) is bool, "请明确选择已成功或未成功。")
        with self.lock:
            j = self.store.get(key)
            check(j["status"] == "unknown", "记录不在待核对状态。", 409)
            item = j["attempts"][-1]
            check(item["result"] == "unknown", "没有可核对的提交。")
            item["result"] = "manual_ok" if confirmed else "manual_no"
            if confirmed:
                j["success"].append(item["court"])
            self._finish(j, "failed", "已手动核对，不自动重放未完成的数量。")
            self.store.log("已手动核对回执：" + ("成功。" if confirmed else "未成功。"), key)
            return j

    def _remaining(self, b):
        with self.lock:
            for j in b.jobs:
                if j["status"] == "stopping":
                    self._finish(j, "stopped", "用户已停止任务。")
            return [j for j in b.jobs if j["status"] in ACTIVE]

    def _end_all(self, b, state, reason):
        with self.lock:
            for j in self._remaining(b):
                self._finish(j, state, reason)

    def _worker(self, bid, b):
        try:
            self._run(b)
        except Exception:
            # 原始网络异常可能包含凭据，绝不直接写入日志或界面。
            self._end_all(b, "failed", "任务发生异常，请核对已有结果。")
        finally:
            try:
                if self.notify and self.store.preferences()["notify"]:
                    summary = " · ".join(
                        f"{j['slot']} {STATUS[j['status']]} {len(j['success'])}/{j['need']}"
                        for j in b.jobs[:3]
                    )
                    if len(b.jobs) > 3:
                        summary += f" 等 {len(b.jobs)} 项"
                    self.notify(
                        ("演练" if b.jobs[0]["mode"] == "demo" else "正式")
                        + " · "
                        + HALLS[b.jobs[0]["hall"]],
                        summary,
                    )
            except Exception:
                self.store.log("桌面通知未送达，请在任务列表查看。")
            finally:
                with self.lock:
                    self._release(bid, b)

    def _pause(self, b, seconds):
        end = time.monotonic() + seconds
        while self._remaining(b):
            left = end - time.monotonic()
            if left <= 0:
                return
            b.wake.wait(left)
            b.wake.clear()

    def _run(self, b):
        first = b.jobs[0]
        run = datetime.fromisoformat(first["runtime"])
        demo = first["mode"] == "demo"
        # Both the shared feed and cancellable wait use seconds. Convert exactly once;
        # the independent demo clock, timeout and execution window remain in seconds.
        interval, limit = (
            self.demo_timing
            if demo
            else (
                b.settings["interval_ms"] / 1000.0,
                b.settings["max_wait"],
            )
        )
        reminded = False
        while self._remaining(b):
            delay = (run - now()).total_seconds()
            if not reminded and 0 < delay <= 60 and self.notify and b.settings["notify"]:
                reminded = True
                try:
                    self.notify(
                        ("演练" if demo else "正式") + " · 即将启动",
                        HALLS[first["hall"]] + " · " + run.strftime("%H:%M") + " 启动，请保持设备唤醒。",
                    )
                except Exception:
                    self.store.log("未能发送启动提醒。")
            if delay <= 0:
                break
            self._pause(b, min(delay, 10))
        if not self._remaining(b):
            return
        # 休眠后错过预约窗口时，宁可显式结束，也不晚几个小时补发。
        late = 0 if first["instant"] else max(0, (now() - run).total_seconds())
        if late >= limit:
            self._end_all(b, "interrupted", "已错过启动窗口，未自动补发。")
            return
        until = time.monotonic() + limit - late
        wall_end = (now() if first["instant"] else run) + timedelta(seconds=limit)
        if demo:
            self._pause(b, min(interval, 0.35))

        def in_window():
            return time.monotonic() < until and now() < wall_end

        last_failed = False
        table = None
        while self._remaining(b) and in_window():
            if first["date"] <= now().date().isoformat():
                self._end_all(b, "failed", "目标日期已到，未补发过期任务。")
                return
            with self.lock:
                unchanged = []
                note = "正在等待所选时段和场地。"
                for j in self._remaining(b):
                    j["queries"] += 1
                    if j["status"] == "querying" and j["note"] == note:
                        unchanged.append(j)
                    else:
                        self._set(j, "querying", note)
                if unchanged:
                    self.store.save(unchanged)  # 更新可见轮次，不重复堆积同一条日志。
            try:
                # 保存记录、争用共享查询锁期间也可能休眠，进入请求前再检查一次。
                fresh = b.feed.fetch(
                    b.client, interval, lambda: not self._remaining(b) or not in_window()
                )
                if fresh is None:
                    break
                table, last_failed = fresh, False
            except QueryError as err:
                if not err.retry:
                    self._end_all(b, "failed", str(err))
                    return
                last_failed = True
                with self.lock:
                    for j in self._remaining(b):
                        self._set(j, "querying", str(err))
            else:
                for j in self._remaining(b):
                    self._handle(b, j, table, until, wall_end)
            if not in_window():
                break
            self._pause(b, max(0, min(interval, until - time.monotonic())))
        with self.lock:
            # 仅区分结束原因，不延长发送期限：空表在截止边界返回属于自然结束；
            # 未查到表、错过可提交候选或明显越过截止时刻不能当作“目标无场”。
            overrun = max(time.monotonic() - until, (now() - wall_end).total_seconds())
            for j in self._remaining(b):
                if last_failed:
                    self._finish(j, "failed", "等待结束，查询仍不可用。")
                elif table is None or overrun >= 1 or self._candidates(j, table):
                    self._finish(j, "interrupted", "已超过执行窗口，未补发后续请求。")
                elif j["attempts"]:
                    self._finish(j, "failed", "等待结束，未达到申请数量。")
                else:
                    self._finish(j, "empty", "等待结束，没有满足条件的目标场地。")

    @staticmethod
    def _candidates(j, table):
        tried = {x["court"] for x in j["attempts"]}
        candidates = [c for c in j["priority"] if c in table.get(j["slot"], ()) and c not in tried]
        if j["policy"] == "enough" and len(candidates) < j["need"] - len(j["success"]):
            return []
        return candidates

    def _handle(self, b, j, table, until, wall_end):
        for court in self._candidates(j, table):
            with self.lock:
                if j["status"] != "querying" or time.monotonic() >= until:
                    return
                current = now()
                if current >= wall_end or j["date"] <= current.date().isoformat():
                    return
                item = {"court": court, "result": "pending", "ts": stamp()}
                j["attempts"].append(item)
                self._set(j, "submitting", f"提交 {court} 号场前已记录意图。")
                current = now()
                if (
                    time.monotonic() >= until
                    or current >= wall_end
                    or j["date"] <= current.date().isoformat()
                ):
                    # 仍未调用 submit；去掉临时意图，避免把未发送误报为回执丢失。
                    j["attempts"].pop()
                    self._finish(j, "interrupted", "记录期间已超过执行窗口，本次未提交。")
                    return
            try:
                result = b.client.submit(j["slot"], court)
            except Exception:
                result = "unknown"
            with self.lock:
                item["result"] = result if result in ("ok", "no") else "unknown"
                if item["result"] == "unknown":
                    self._finish(j, "unknown", "提交结果不明。")
                    return
                if result == "ok":
                    j["success"].append(court)
                if j["status"] == "stopping":
                    self._finish(j, "stopped", "已停止，保留已收到的回执。")
                    return
                if len(j["success"]) >= j["need"]:
                    self._finish(j, "success", "完成。")
                    return
                self._set(
                    j, "querying", f"{court} 号场" + ("已确认。" if result == "ok" else "被明确拒绝。")
                )
                if len(j["attempts"]) >= len(j["priority"]):
                    self._finish(j, "failed", "所选场地已尝试完毕。")
                    return

    def shutdown(self, timeout=8):
        with self.lock:
            self.closing = True
            threads = []
            for bid, b in list(self.batches.items()):
                threads.append(b.thread)
                if any(j["status"] in ACTIVE for j in b.jobs):
                    self.stop(bid, True)
        until = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0, until - time.monotonic()))
        return not any(t.is_alive() for t in threads)
