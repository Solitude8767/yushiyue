"""只绑定本机的 HTTP 数据层，桌面生命周期由调用方管理。"""

from __future__ import annotations

import csv
import io
import secrets
import threading
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.serving import WSGIRequestHandler, make_server

from . import VENUE_SCHEME, VERSION, updates
from .intake import LinkInbox
from .model import (
    ACTIVE,
    DEFAULT,
    HALLS,
    SCENARIOS,
    SLOTS,
    STATUS,
    TIMING_LIMITS,
    Problem,
    check,
    enum,
    now,
    obj,
)

WEB = Path(__file__).resolve().parent / "web"


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        # 不转储请求地址或客户端数据。
        pass


def table(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return Response("\ufeff" + stream.getvalue(), content_type="text/csv; charset=utf-8")


def make_app(engine, secret, origin, desktop=None, inbox=None):
    inbox = inbox if inbox is not None else LinkInbox()
    app = Flask("yushiyue", static_folder=None)
    app.json.sort_keys = False
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024
    store = engine.store

    @app.before_request
    def guard():
        address = origin()
        check(
            "http://" + request.host == address and request.remote_addr == "127.0.0.1",
            "本机地址不匹配。",
            403,
        )
        if request.path.startswith("/api/"):
            token = request.headers.get("X-Yu-Session", "")
            check(
                token.isascii() and secrets.compare_digest(token, secret), "请重新打开本机客户端。", 403
            )
            check(request.headers.get("Origin", address) == address, "请求来源不匹配。", 403)
            if request.method == "POST":
                check(request.is_json, "仅支持 JSON 参数。", 415)
                obj(request.get_json())

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'"
        )
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["X-Frame-Options"] = "DENY"
        if request.path.startswith("/api/") or request.path == "/":
            r.headers["Cache-Control"] = "no-store"
        return r

    @app.errorhandler(Problem)
    def failed(error):
        return jsonify(error=str(error)), error.code

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error="请求格式、地址或大小不符合要求。"), error.code

    @app.errorhandler(Exception)
    def unexpected(_error):
        try:
            store.log("本地服务处理失败。未记录请求原文。")
        except Exception:
            pass
        return jsonify(error="本地操作未完成，请检查数据目录与可用空间。"), 500

    @app.get("/")
    def index():
        return send_from_directory(WEB, "index.html")

    @app.get("/ui/<name>")
    def static_resource(name):
        check(
            name
            in ("style.css", "app.js", "intake.js", "icons.js", "brand.mp4", "badminton_avatar.ico"),
            "资源不存在。",
            404,
        )
        return send_from_directory(WEB, name)

    @app.get("/api/meta")
    def meta():
        return jsonify(
            version=VERSION,
            venue_scheme=VENUE_SCHEME,
            halls=HALLS,
            slots=SLOTS,
            status=STATUS,
            active=sorted(ACTIVE),
            scenarios=SCENARIOS,
            defaults=DEFAULT,
            timing_limits=TIMING_LIMITS,
            desktop=bool(desktop),
            receive_link=inbox.source is not None,
            receive_seconds=inbox.wait,
            saved_key=inbox.saved_status(),
            release=updates.RELEASE_PAGE,
            directory=str(store.root),
        )

    @app.get("/api/state")
    def state():
        with store.lock:
            data = {"now": now().isoformat(timespec="seconds"), "revision": store.revision}
            if request.args.get("revision") != str(store.revision):
                data.update(jobs=store.jobs(), settings=store.preferences(), templates=store.templates())
        return jsonify(data)

    @app.post("/api/links/open")
    def open_link():
        check(not engine.closing, "程序正在退出。", 409)
        return jsonify(inbox.begin(request.json))

    @app.post("/api/links/status")
    def link_status():
        return jsonify(inbox.status(request.json.get("ticket")))

    @app.post("/api/links/forget")
    def forget_link():
        if request.json.get("reset") is True:
            inbox.reset()
        else:
            inbox.forget(request.json.get("ticket"))
        return jsonify(ok=True)

    @app.post("/api/links/reuse")
    def reuse_link():
        return jsonify(inbox.retain(request.json.get("ticket"), request.json.get("keep")))

    @app.get("/api/links/saved")
    def saved_status():
        return jsonify(inbox.saved_status())

    @app.post("/api/links/remember")
    def remember_link():
        check(not engine.closing, "程序正在退出。", 409)
        return jsonify(inbox.remember(request.json))

    @app.post("/api/links/forget-saved")
    def forget_saved_link():
        return jsonify(inbox.forget_saved(request.json))

    @app.post("/api/links/recall")
    def recall_link():
        check(not engine.closing, "程序正在退出。", 409)
        return jsonify(inbox.recall(request.json, engine.check_key))

    @app.post("/api/tasks")
    def create():
        if "link_ticket" in request.json:
            return jsonify(inbox.book(request.json["link_ticket"], request.json, engine.create)), 201
        return jsonify(engine.create(request.json)), 201

    @app.post("/api/check")
    def validate():
        if "link_ticket" in request.json:
            return jsonify(inbox.verify(request.json["link_ticket"], request.json, engine.check_key))
        return jsonify(engine.check_key(request.json))

    @app.post("/api/tasks/<key>/stop")
    def stop(key):
        return jsonify(changed=engine.stop(key))

    @app.post("/api/batches/<key>/stop")
    def stop_batch(key):
        return jsonify(changed=engine.stop(key, True))

    @app.post("/api/tasks/<key>/resolve")
    def resolve(key):
        return jsonify(engine.reconcile(key, request.json.get("confirmed")))

    @app.post("/api/settings")
    def settings():
        return jsonify(store.settings(request.json))

    @app.get("/api/backup")
    def backup():
        return jsonify(store.backup())

    @app.post("/api/restore")
    def restore():
        store.restore(request.json)
        return jsonify(ok=True)

    @app.post("/api/import-v6")
    def legacy():
        return jsonify(store.import_legacy(request.json))

    @app.post("/api/templates")
    def templates():
        return jsonify(store.save_template(request.json))

    @app.post("/api/templates/<key>/delete")
    def delete(key):
        store.delete_template(key)
        return jsonify(ok=True)

    @app.post("/api/history/clear")
    def clear():
        mode = enum(request.json.get("mode"), ("demo", "live"), "清理范围")
        with engine.lock:
            return jsonify(count=store.clear_history(mode))

    @app.get("/api/history.csv")
    def history_export():
        mode = enum(request.args.get("mode", "all"), ("demo", "live", "all"), "导出范围")
        rows = [
            [
                "任务编号",
                "批次",
                "类型",
                "场馆",
                "预约日期",
                "时段",
                "申请",
                "已确认",
                "场号",
                "结果",
                "启动时间",
                "备注",
            ]
        ]
        for j in store.jobs():
            if mode != "all" and mode != j["mode"]:
                continue
            if request.args.get("today") == "true" and not j["created"].startswith(
                now().date().isoformat()
            ):
                continue
            if any(
                request.args.get(field, "all") not in ("all", "", j[field])
                for field in ("date", "hall", "status")
            ):
                continue
            rows.append(
                [
                    j["id"],
                    j["batch"],
                    "演练" if j["mode"] == "demo" else "正式",
                    HALLS[j["hall"]],
                    j["date"],
                    j["slot"],
                    j["need"],
                    len(j["success"]),
                    "、".join(map(str, j["success"])),
                    STATUS[j["status"]],
                    j["runtime"],
                    j["note"],
                ]
            )
        return table(rows)

    @app.get("/api/logs")
    def logs():
        cursor = request.args.get("after", "0")
        check(cursor.isascii() and cursor.isdigit() and len(cursor) <= 16, "日志游标无效。")
        job = request.args.get("job")
        return jsonify(items=store.logs(int(cursor), job))

    @app.post("/api/logs/clear")
    def clear_logs():
        store.clear_logs()
        return jsonify(ok=True)

    @app.get("/api/logs.csv")
    def log_export():
        rows = [["序号", "北京时间", "任务", "信息"]] + [
            list(row.values()) for row in store.logs(limit=5100)
        ]
        return table(rows)

    @app.post("/api/updates")
    def update_check():
        return jsonify(updates.latest())

    @app.post("/api/update-download")
    def update_download():
        return jsonify(updates.stage(store.root, request.json.get("tag")))

    @app.post("/api/window/<action>")
    def window(action):
        check(desktop is not None, "此功能仅在桌面版可用。", 409)
        enum(action, ("tray", "quit", "releases", "folder"), "窗口操作")
        return jsonify(message=desktop.action(action))

    return app


class Host:
    def __init__(self, engine, desktop=None, inbox=None):
        self.secret = secrets.token_urlsafe(32)
        self.inbox = inbox if inbox is not None else LinkInbox()
        self.app = make_app(engine, self.secret, lambda: self.origin, desktop, self.inbox)
        self.server = make_server("127.0.0.1", 0, self.app, threaded=True, request_handler=QuietHandler)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.url = self.origin + "/#" + self.secret
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )

    def start(self):
        self.thread.start()
        return self.url

    def close(self):
        self.inbox.close()
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(3)
        self.server.server_close()
