"""羽时约 v7 Windows 入口。无设备授权和激活要求。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from ysy import VERSION
from ysy.desktop import Desktop, SingleInstance
from ysy.engine import Engine
from ysy.store import Store
from ysy.webapp import Host


def self_test(store, file):
    """对打包后的真实文件、回执和 SQLite 做无网络自检。"""
    from datetime import timedelta

    import requests

    from ysy.model import HOST, SLOTS, now
    from ysy.webapp import make_app

    def offline(*args, **kwargs):
        raise RuntimeError("自检不允许外部请求。")

    requests.Session.request = offline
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
        checks["settings"] = c.post("/api/restore", json=c.get("/api/backup").json).status_code == 200
        link = f"https://{HOST}/weixinordernewv7.aspx?lxbh=A&wxkey=TEST_ONLY_LINK%2Babc"
        r = c.post("/api/links/open", json=dict(action="paste", confirm_import=True, link=link))
        checks["link"] = r.status_code == 200 and r.json["state"] == "ready" and r.json["hall"] == "A"
        checks["no_echo"] = all(
            "TEST_ONLY_LINK" not in raw
            for raw in [r.text, c.get("/api/state").text, c.get("/api/backup").text]
        )
        token = {"ticket": r.json["ticket"]}
        c.post("/api/links/forget", json=token)
        checks["receipt_cleared"] = c.post("/api/links/status", json=token).status_code == 410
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
            "羽时约",
            0x10,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
