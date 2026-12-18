"""Windows shell. UI and tasks remain usable even if the optional tray fails."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import threading
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path

from . import APP_NAME, VERSION
from .clipboard import VenueClipboard
from .engine import Engine
from .intake import LinkInbox
from .model import Problem, check
from .remembered import RememberedKey
from .updates import RELEASE_PAGE
from .webapp import WEB, Host


class SingleInstance:
    """Per-data-directory Windows event, also used to restore the first window."""

    def __init__(self, root):
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        self.k.CreateEventW.restype = wintypes.HANDLE
        self.k.SetEvent.argtypes = [wintypes.HANDLE]
        self.k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.k.CloseHandle.argtypes = [wintypes.HANDLE]
        name = hashlib.sha256(str(Path(root).resolve()).lower().encode()).hexdigest()[:20]
        ctypes.set_last_error(0)
        self.handle = self.k.CreateEventW(None, False, False, "Local\\YuShiYue.v7." + name)
        err = ctypes.get_last_error()
        if not self.handle:
            raise OSError(err, "无法建立单实例事件。")
        self.first = err != 183
        if not self.first:
            self.k.SetEvent(self.handle)
        self.done = threading.Event()
        self.thread = None

    def listen(self, callback):
        def worker():
            while not self.done.is_set():
                result = self.k.WaitForSingleObject(self.handle, 200)
                if result == 0:
                    callback()
                elif result != 258:
                    break

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def close(self):
        self.done.set()
        if self.thread:
            self.thread.join(1)
        if self.handle:
            self.k.CloseHandle(self.handle)
        self.handle = None


class Desktop:
    def __init__(self, store):
        self.store = store
        self.engine = Engine(store, notify=self.notify)
        self.window = None
        self.icon = None
        self.tray_ok = threading.Event()
        self.quitting = threading.Event()
        self.exiting = False
        self.hidden = False
        self.close_lock = threading.Lock()
        self.ended = threading.Event()
        self.tray_thread = None

    def restore(self, *_):
        if self.quitting.is_set() or self.window is None:
            return
        try:
            self.window.show()
            self.window.restore()
            self.hidden = False
        except Exception:
            self.store.log("恢复窗口失败。")

    def _tray_failed(self):
        self.tray_ok.clear()
        if self.hidden:
            self.restore()

    def start_tray(self):
        def run():
            try:
                import pystray
                from PIL import Image
                from pystray._util import win32

                desktop = self

                # pystray 0.19.5 默认并不检查 NIM_ADD 的返回值。
                class CheckedIcon(pystray.Icon):
                    def _show(self):
                        self._assert_icon_handle()
                        data = win32.NOTIFYICONDATAW(
                            cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW),
                            hWnd=self._hwnd,
                            hID=id(self),
                            uFlags=win32.NIF_MESSAGE | win32.NIF_ICON | win32.NIF_TIP,
                            uCallbackMessage=win32.WM_NOTIFY,
                            hIcon=self._icon_handle,
                            szTip=self.title,
                        )
                        if not win32.Shell_NotifyIcon(win32.NIM_ADD, data):
                            desktop._tray_failed()
                            raise RuntimeError("托盘注册失败")

                def ready(icon):
                    try:
                        if self.ended.is_set():
                            icon.stop()
                            return
                        icon.visible = True
                        self.tray_ok.set()
                    except Exception:
                        self._tray_failed()
                        self.store.log("托盘图标不可用，将保持窗口可见。")
                        icon.stop()

                def close(*_):
                    self.restore()
                    self.ask_close()

                items = pystray.Menu(
                    pystray.MenuItem("显示" + APP_NAME, self.restore, default=True),
                    pystray.MenuItem("退出…", close),
                )
                with Image.open(WEB / "badminton_avatar.ico") as src:
                    picture = src.convert("RGBA")
                self.icon = CheckedIcon("YuShiYue7", picture, APP_NAME, items)
                self.icon.run(ready)
            except Exception:
                if not self.ended.is_set():
                    self.store.log("托盘初始化失败，仍可正常使用主窗口。")
            finally:
                self._tray_failed()

        self.tray_thread = threading.Thread(target=run, name="YuTray", daemon=True)
        self.tray_thread.start()

    def notify(self, title, message):
        if not self.quitting.is_set() and self.tray_ok.is_set() and self.icon:
            self.icon.notify(message[:230], title[:56])

    def ask_close(self):
        if self.exiting:
            return True
        if not self.quitting.is_set():

            def ask():
                try:
                    if self.window.evaluate_js("typeof window.yuClose === 'function'") is True:
                        self.window.evaluate_js("window.yuClose()")
                        return
                except Exception:
                    pass
                if (
                    ctypes.windll.user32.MessageBoxW(
                        None, "界面暂不可用。停止任务并退出羽时约？", APP_NAME, 0x34
                    )
                    == 6
                ):
                    self.request_exit()

            threading.Timer(0.08, ask).start()
        return False

    def request_exit(self):
        with self.close_lock:
            if self.quitting.is_set():
                return
            self.quitting.set()

        def orderly():
            try:
                clean = self.engine.shutdown(8)
                if not clean:
                    self.store.log("网络请求未在期限内结束，将保留提交意图，重启后手动核对。")
            finally:
                self.exiting = True
                if self.window:
                    self.window.destroy()

        self.engine.closing = True
        threading.Timer(0.18, orderly).start()

    def action(self, action):
        if action == "tray":
            check(
                self.tray_ok.is_set()
                and self.icon
                and self.icon.visible
                and self.tray_thread.is_alive(),
                "系统托盘尚不可用，已保留主窗口。",
                409,
            )
            try:
                self.hidden = True
                self.window.hide()
                check(self.tray_ok.is_set(), "托盘已断开。", 409)
                self.store.log("已最小化到托盘。")
                return ""
            except Exception:
                self.restore()
                raise Problem("未能最小化，已恢复主窗口。", 409) from None
        if action == "quit":
            self.request_exit()
            return "正在安全停止后台任务…"
        if action == "folder":
            os.startfile(self.store.root)
            return ""
        if action == "releases":
            webbrowser.open_new_tab(RELEASE_PAGE)
            return ""
        raise Problem("未知操作。")

    def shutdown(self):
        self.ended.set()
        self.quitting.set()
        clean = self.engine.shutdown(0.5 if self.exiting else 8)
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass
        if self.tray_thread:
            self.tray_thread.join(2)
        return clean

    def run(self, instance, probe=None):
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["ALLOW_FILE_URLS"] = False
        try:
            # Loading the adapter alone does not inspect the clipboard.
            source = VenueClipboard() if os.name == "nt" else None
        except AttributeError, OSError:
            source = None
        if probe:
            # A synthetic reader is the only source used by the hidden-window check.
            # No access to clipboard or platform even if the UI changes in future.
            import requests

            from .model import HOST, SLOTS, venue_link

            def offline(*_args, **_kwargs):
                raise RuntimeError("联网在窗口检查中禁用。")

            requests.sessions.Session.request = offline

            class TestCopy:
                number = 10
                calls = 0

                def sequence(self):
                    return self.number

                def receive(self, expected):
                    self.calls += 1
                    return venue_link(
                        f"http://{HOST}/weixinordernewv7.aspx?lxbh=A&wxkey=FAKE_LINK_ONLY%2B"
                    )

            native_available = source is not None
            source = TestCopy()

        slot = RememberedKey(self.store.root) if os.name == "nt" else None
        host = Host(self.engine, self, LinkInbox(source, vault=slot))
        url = host.start()
        results = {"version": VERSION, "ok": False}
        try:
            self.window = webview.create_window(
                APP_NAME,
                url=url,
                width=1360,
                height=878,
                min_size=(940, 640),
                hidden=bool(probe),
                focus=not probe,
                background_color="#F4F6F3",
                text_select=True,
            )
            self.window.events.closing += self.ask_close

            def start():
                if not probe:
                    instance.listen(self.restore)
                    self.start_tray()
                    return
                try:
                    until = time.monotonic() + 28
                    while time.monotonic() < until:
                        if self.window.evaluate_js("document.body.dataset.ready === 'true'"):
                            break
                        time.sleep(0.2)
                    else:
                        raise TimeoutError
                    results["webview"] = self.window.evaluate_js(
                        "document.querySelector('h1').textContent"
                    )
                    results["one_click_opt_in"] = self.window.evaluate_js(
                        "!!document.querySelector('#quick-key [data-act=wechat]') && !document.querySelector('[data-act=recall]')"
                    )
                    self.window.evaluate_js("document.querySelector('[data-act=quick]').click()")
                    for _ in range(70):
                        if self.window.evaluate_js("!!document.querySelector('.job-row .success')"):
                            break
                        time.sleep(0.15)
                    else:
                        raise TimeoutError
                    results["demo"] = self.store.jobs()[0]["status"]
                    # Render details and exercise a native close-confirmation entry point without touching the desktop.
                    self.window.evaluate_js("document.querySelector('.job-row').click()")
                    results["receipt"] = self.window.evaluate_js(
                        "!!document.querySelector('dialog[open] .receipt')"
                    )
                    self.window.evaluate_js("document.querySelector('[data-act=dismiss]').click()")
                    self.window.evaluate_js("document.querySelector('[data-act=about]').click()")
                    # Chromium may defer media while a WebView is hidden.
                    # The separate Edge interaction test exercises decoding/playback.
                    results["media_controls"] = self.window.evaluate_js(
                        "!!document.querySelector('dialog[open] video[controls]')"
                    )
                    self.window.evaluate_js("document.querySelector('[data-act=dismiss]').click()")
                    self.window.evaluate_js(
                        "document.querySelector('[data-act=go][data-value=home]').click()"
                    )
                    self.window.evaluate_js("document.querySelector('[data-act=wechat]').click()")
                    self.window.evaluate_js(
                        "document.querySelector('[data-act=intake][data-value=next]').click()"
                    )

                    def wait_for(selector):
                        for _ in range(90):
                            if self.window.evaluate_js(
                                "!!document.querySelector(" + json.dumps(selector) + ")"
                            ):
                                return
                            time.sleep(0.12)
                        raise TimeoutError()

                    wait_for(".intake-status.listening")
                    results["http_edition"] = self.window.evaluate_js(
                        """document.title.includes("HTTP版") &&
                           document.querySelector(".http-warning")?.textContent.includes("明文")"""
                    )
                    results["link_adapter_loaded"] = native_available
                    results["ignores_previous"] = source.calls == 0
                    source.number += 1
                    wait_for(".intake-status.imported")
                    results["one_copy"] = bool(
                        source.calls == 1
                        and host.inbox.link
                        and host.inbox.link.key == "FAKE_LINK_ONLY+"
                    )
                    results["link_not_displayed"] = self.window.evaluate_js(
                        "!document.body.innerHTML.includes('FAKE_LINK_ONLY')"
                    )
                    self.window.evaluate_js("document.querySelector('[data-act=check-key]').click()")
                    wait_for("dialog[open] [data-act=confirm]")
                    results["http_consent"] = self.window.evaluate_js(
                        """document.querySelector("dialog[open]").textContent.includes("HTTP 明文") &&
                           document.querySelector("dialog[open] [data-act=confirm]").textContent.includes("明文")"""
                    )
                    # Exercise the packaged one-click path using only our temporary slot and
                    # a local, read-only test double. Real transport remains disabled above.
                    queries = []

                    class ProbeQuery:
                        def __init__(self, plan, value, _prefs):
                            if value != "FAKE_LINK_ONLY+" or "order" in plan:
                                raise AssertionError
                            self.hall = plan["hall"]

                        def query(self):
                            queries.append(self.hall)
                            return {SLOTS[0]: {2}}

                        def close(self):
                            pass

                    self.engine.make_client = ProbeQuery

                    def click_probe(selector):
                        wait_for("body:not([aria-busy=true]) " + selector)
                        self.window.evaluate_js(
                            "document.querySelector(" + json.dumps(selector) + ").click()"
                        )

                    click_probe("dialog [data-act=confirm]")
                    wait_for(".intake-status.verified")
                    click_probe("[data-value=remember]")
                    wait_for("#remember-permission")
                    results["one_click_opt_in"] = bool(
                        results["one_click_opt_in"]
                        and not slot.path.exists()
                        and self.window.evaluate_js(
                            "!document.querySelector('#remember-permission').checked"
                        )
                    )
                    click_probe("#remember-permission")
                    click_probe("dialog [data-act=confirm]")
                    wait_for("[data-value=erase]")
                    results["protected_slot"] = (
                        slot.status()["state"] == "ready"
                        and b"FAKE_LINK_ONLY" not in slot.path.read_bytes()
                    )
                    click_probe("[data-act=go][data-value=home]")
                    click_probe("#quick-key [data-act=recall]")
                    wait_for(".intake-status.verified")
                    results["one_click_recall"] = bool(
                        queries == ["A", "A"]
                        and source.calls == 1
                        and host.inbox.recalled
                        and len(self.store.jobs()) == 1
                        and self.window.evaluate_js(
                            "!document.body.innerHTML.includes('FAKE_LINK_ONLY')"
                        )
                    )
                    click_probe("[data-value=erase]")
                    click_probe("dialog [data-act=confirm]")
                    wait_for("#key")
                    for _ in range(30):
                        if host.inbox.link is None:
                            break
                        time.sleep(0.1)
                    results["link_cleared"] = host.inbox.link is None and not slot.path.exists()
                    click_probe("[data-act=go][data-value=settings]")
                    wait_for("#pref-interval")
                    results["poll_ui"] = self.window.evaluate_js(
                        """document.querySelector('#pref-timeout').value === '3'
                        && document.querySelector('#pref-interval').value === '150'
                        && document.querySelector('#pref-max_wait').value === '30'
                        && document.querySelector('#poll-preview').textContent.includes('0.15 秒')
                        && document.querySelector('#pref-interval').getAttribute('aria-label').includes('ms')"""
                    )
                    self.window.evaluate_js("document.querySelector('#pref-interval').value='253'")
                    click_probe("[data-act=save-prefs]")
                    wait_for("body:not([aria-busy=true]) #pref-interval")
                    results["poll_saved"] = self.store.preferences()["interval_ms"] == 253
                    click_probe("[data-act=timing-reset]")
                    click_probe("[data-act=save-prefs]")
                    wait_for("body:not([aria-busy=true]) #pref-interval")
                    results["poll_reset"] = self.store.preferences()["interval_ms"] == 150
                    self.window.evaluate_js("window.yuClose()")
                    results["close_dialog"] = self.window.evaluate_js(
                        "!!document.querySelector('dialog[open] [data-act=quit]')"
                    )
                    results["ok"] = (
                        results["webview"] == "控制中心"
                        and results["demo"] == "success"
                        and results["receipt"]
                        and results["close_dialog"]
                        and results["media_controls"]
                        and results["link_adapter_loaded"]
                        and results["ignores_previous"]
                        and results["one_copy"]
                        and results["link_not_displayed"]
                        and results["link_cleared"]
                        and results["http_edition"]
                        and results["http_consent"]
                        and results["poll_ui"]
                        and results["poll_saved"]
                        and results["poll_reset"]
                        and results["one_click_opt_in"]
                        and results["protected_slot"]
                        and results["one_click_recall"]
                    )
                except Exception as error:
                    results["error_type"] = type(error).__name__
                finally:
                    self.request_exit()

            webview.start(
                start,
                gui="edgechromium",
                private_mode=True,
                debug=False,
                storage_path=str(self.store.root / "webview"),
            )
        finally:
            host.close()
            if probe:
                Path(probe).write_text(json.dumps(results, ensure_ascii=False), encoding="utf8")
        return 0 if not probe or results["ok"] else 1
