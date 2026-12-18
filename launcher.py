"""羽时约 v7 Windows 入口。无设备授权和激活要求。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from ysy import APP_NAME, VERSION
from ysy.desktop import Desktop, SingleInstance
from ysy.engine import Engine
from ysy.store import Store
from ysy.webapp import Host


def self_test(store, file):
    """对打包后的真实文件、回执和 SQLite 做无网络自检。"""
    from datetime import timedelta
    from urllib.parse import parse_qs, urlsplit

    import requests

    from ysy.model import DEFAULT, HOST, SLOTS, now
    from ysy.provider import LiveProvider
    from ysy.remembered import RememberedKey
    from ysy.webapp import make_app

    def offline(*args, **kwargs):
        raise RuntimeError("自检不允许外部请求。")

    # 拦截传输层：本进程只跑这次自检，所有真实发送都被禁止。
    requests.Session.send = offline
    engine = Engine(store, demo_timing=(0.04, 0.45))
    checks = {}
    try:
        c = make_app(engine, "test", lambda: "http://localhost").test_client()
        c.environ_base["HTTP_X_YU_SESSION"] = "test"
        for name in [
            "/",
            "/ui/style.css",
            "/ui/icons.js",
            "/ui/app.js",
            "/ui/intake.js",
            "/ui/badminton_avatar.ico",
            "/api/meta",
        ]:
            with c.get(name) as r:
                checks[name] = r.status_code == 200 and len(r.data) > 100
        with c.get("/ui/brand.mp4", headers={"Range": "bytes=0-31"}) as r:
            checks["video"] = r.status_code == 206
        for scene, expected in [("delayed", "success"), ("unknown", "unknown")]:
            body = {
                "hall": "A",
                "mode": "demo",
                "instant": True,
                "scenario": scene,
                "order": {SLOTS[0]: 1},
                "date": (now().date() + timedelta(days=1)).isoformat(),
            }
            req = c.post("/api/tasks", json=body)
            key = req.json["ids"][0]
            for _ in range(100):
                if not engine.batches:
                    break
                time.sleep(0.02)
            j = store.get(key)
            checks[scene] = j["status"] == expected and len(j["attempts"]) == 1
        checks["recoverable"] = (
            c.post(f"/api/tasks/{key}/resolve", json={"confirmed": False}).json["status"] == "failed"
        )
        backup = c.get("/api/backup").json
        checks["settings"] = c.post("/api/restore", json=backup).status_code == 200
        config = c.get("/api/state").json["settings"]
        checks["poll_defaults"] = (config["timeout"], config["interval_ms"], config["max_wait"]) == (
            3,
            150,
            30,
        )
        checks["poll_backup"] = (
            backup["settings"]["interval"] == 1 and backup["settings"]["interval_ms"] == 150
        )
        adjusted = dict(config, interval_ms=215)
        checks["poll_roundtrip"] = (
            c.post("/api/settings", json=adjusted).status_code == 200
            and c.get("/api/state").json["settings"]["interval_ms"] == 215
            and c.post("/api/restore", json=backup).status_code == 200
            and c.get("/api/state").json["settings"] == config
        )
        link = f"http://{HOST}/weixinordernewv7.aspx?lxbh=A&wxkey=TEST_ONLY_LINK%2Babc"
        r = c.post("/api/links/open", json=dict(action="paste", confirm_import=True, link=link))
        checks["link"] = r.status_code == 200 and r.json["state"] == "ready" and r.json["hall"] == "A"
        checks["no_echo"] = all(
            "TEST_ONLY_LINK" not in raw
            for raw in [r.text, c.get("/api/state").text, c.get("/api/backup").text]
        )
        token = {"ticket": r.json["ticket"]}
        checks["http_only"] = c.get("/api/meta").json["venue_scheme"] == "http"
        unapproved = dict(hall="A", confirm_live=True, link_ticket=token["ticket"])
        denied = c.post("/api/check", json=unapproved)
        checks["http_gate"] = denied.status_code == 400 and "HTTP" in denied.json["error"]

        # 验证打包后实际构造的 HTTP 请求；只使用合成值，在发出前截断。
        methods = []
        marker = "TEST_ONLY+ABC/="
        client = LiveProvider({"hall": "A", "date": "2099-01-02"}, marker, DEFAULT)

        def capture(req, **kwargs):
            url = urlsplit(req.url)
            get = req.method == "GET"
            fields = parse_qs(url.query if get else req.body)
            if (
                url.scheme != "http"
                or url.netloc != HOST
                or url.path != ("/GetForm.aspx" if get else "/HomefuntionV2json.aspx")
                or kwargs["timeout"] != 3
                or kwargs["allow_redirects"]
                or kwargs.get("proxies")
                or fields.get("wxkey") != [marker]
            ):
                raise ValueError("协议自检未通过。")
            if not get and (
                req.headers.get("Origin") != "http://" + HOST
                or not req.headers.get("Referer", "").startswith(
                    "http://" + HOST + "/weixinordernewv7.aspx?"
                )
                or "wxkey" in req.headers["Referer"].lower()
            ):
                raise ValueError("提交来源自检未通过。")
            methods.append(req.method)
            row = dict(timemc="08:00", endtimemc="08:30", c2="i")
            response = requests.Response()
            response.status_code = 200
            response._content = json.dumps([True, {"rows": [row]}] if get else [True]).encode()
            response._content_consumed = True
            return response

        client.session.send = capture
        try:
            checks["http_query"] = client.query() == {SLOTS[0]: {2}}
            checks["http_submit"] = client.submit(SLOTS[0], 2) == "ok" and methods == ["GET", "POST"]
        finally:
            client.close()
        c.post("/api/links/forget", json=token)
        checks["receipt_cleared"] = c.post("/api/links/status", json=token).status_code == 410
        if os.name == "nt":
            # run() always receives a fresh TemporaryDirectory for either test mode.
            local = RememberedKey(store.root)
            checks["empty_slot"] = local.status()["state"] == "empty"
            record = local.save(marker, 1)
            reopened = RememberedKey(store.root)
            checks["local_protection"] = (
                marker.encode() not in local.path.read_bytes()
                and reopened.recall(record["id"])[0] == marker
                and marker not in c.get("/api/backup").text
            )
            reopened.erase(record["id"])
            checks["local_forget"] = not local.path.exists()
    finally:
        engine.shutdown()
    result = {"version": VERSION, "ok": all(checks.values()), "checks": checks}
    Path(file).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    return 0 if result["ok"] else 1


def run(args, root):
    instance = None
    if os.name == "nt":
        instance = SingleInstance(root)
        if not instance.first:
            instance.close()
            if not (args.web or args.self_test or args.window_test):
                import ctypes

                ctypes.windll.user32.MessageBoxW(
                    None,
                    "已有羽时约在运行，已请求显示该窗口。\n\n"
                    "如果标题没有「7.3 HTTP版」，请先确认没有等待或执行中的任务，"
                    "在原版托盘菜单中选择「退出…」→「退出程序」，再打开 7.3 HTTP 版。仅最小化不能切换。",
                    APP_NAME,
                    0x40,
                )
            return 0
    store = Store(root)
    clean = True
    try:
        if args.self_test:
            return self_test(store, args.self_test)
        if args.web:
            e = Engine(store)
            h = Host(e)
            try:
                print(h.start(), flush=True)
                h.thread.join()
            except KeyboardInterrupt:
                pass
            finally:
                h.close()
                clean = e.shutdown()
            return 0
        desktop = Desktop(store)
        try:
            return desktop.run(instance, args.window_test)
        finally:
            clean = desktop.shutdown()
    finally:
        if instance:
            instance.close()
        if clean:
            store.close()


def main():
    parser = argparse.ArgumentParser()
    tests = parser.add_mutually_exclusive_group()
    tests.add_argument("--self-test", metavar="RESULT_JSON")
    tests.add_argument("--window-test", metavar="RESULT_JSON")
    tests.add_argument("--web", action="store_true", help="源码开发模式，在控制台输出一次性本机地址")
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    probe = args.self_test or args.window_test
    if args.web and sys.stdout is None:
        return 2
    try:
        if probe:
            with tempfile.TemporaryDirectory(prefix="yu-check-", ignore_cleanup_errors=True) as tmp:
                return run(args, Path(tmp))
        root = args.data_dir or Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "YuShiYue" / "7"
        return run(args, root)
    except Exception as error:
        if probe:
            Path(probe).write_text(
                json.dumps({"ok": False, "error_type": type(error).__name__}), encoding="utf8"
            )
            return 1
        if sys.stderr is not None:
            raise
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "启动失败，请检查 WebView2 运行时与本地数据目录权限。\n错误类型：" + type(error).__name__,
            APP_NAME,
            0x10,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
