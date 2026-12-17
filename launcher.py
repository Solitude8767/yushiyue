from __future__ import annotations

import os
import socket
import threading
import time
import ctypes
from datetime import datetime
from pathlib import Path
from tkinter import Tk, filedialog

import webview

try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    pystray = None
    Image = None
    ImageDraw = None

import reserve_web_app
from license_guard import verify_license


APP_TITLE = "羽时约"
APP_ICON_FILENAME = "badminton_avatar.ico"
APP_URL = "http://127.0.0.1:5000/"
HOST = "127.0.0.1"
PORT = 5000
LOG_PATH = reserve_web_app.RUN_LOG_PATH


def get_app_dir() -> Path:
    return Path(reserve_web_app.get_app_dir())


def get_icon_path() -> Path:
    return get_app_dir() / APP_ICON_FILENAME


def show_license_error(result: dict):
    if result.get("reason") == "机器码不匹配。":
        message = (
            "程序禁止转发！！！\n\n"
            f"{result.get('message', '授权证书绑定的机器码与当前设备不匹配。')}\n\n"
            f"当前设备机器码：\n{result.get('machine_code', '-')}"
        )
        title = "程序禁止转发"
    else:
        message = (
            f"{result.get('message', '授权检查失败。')}\n\n"
            f"当前设备机器码：\n{result.get('machine_code', '-')}\n\n"
            f"请将机器码发送给授权方，获取 license.cert 后放到 EXE 同目录。\n"
            f"证书路径：\n{result.get('license_path', '-')}"
        )
        title = "授权检查失败"
    try:
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
    except Exception:
        print(message)


def show_license_info(message: str):
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "选择授权证书", 0x40)
    except Exception:
        print(message)


def select_license_file() -> str:
    try:
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="请选择授权证书 license.cert",
            filetypes=[
                ("授权证书", "*.cert *.json *.license"),
                ("所有文件", "*.*"),
            ],
        )
        root.destroy()
        return path or ""
    except Exception:
        return ""


def check_license_before_start() -> dict:
    result = verify_license()
    if result["ok"]:
        return result

    selectable_reasons = {
        "未找到授权证书。",
        "授权证书不属于当前程序。",
        "授权证书格式错误。",
        "授权证书签名无效。",
    }
    if result.get("reason") not in selectable_reasons:
        return result

    show_license_info(
        f"{result.get('message', '授权证书不可用。')}\n\n"
        "请在接下来的窗口中选择可用于羽时约.exe 的授权证书文件。\n\n"
        f"当前设备机器码：\n{result.get('machine_code', '-')}"
    )
    selected_path = select_license_file()
    if not selected_path:
        return result

    selected_result = verify_license(selected_path)
    if selected_result["ok"]:
        selected_result["selected_license_path"] = selected_path
    return selected_result

def write_launcher_log(message: str):
    reserve_web_app.append_run_log(f"启动器 | {message}")


def is_port_open(host: str = HOST, port: int = PORT) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        return sock.connect_ex((host, port)) == 0


class LauncherApi:
    def __init__(self):
        self._server_thread: threading.Thread | None = None
        self._window = None
        self._tray_icon = None
        self._allow_close = False
        self._close_dialog_pending = False

    def bind_window(self, window):
        self._window = window

    def get_initial_state(self):
        return {
            "appTitle": APP_TITLE,
            "appUrl": APP_URL,
            "logPath": LOG_PATH,
            "settingsPath": reserve_web_app.SETTINGS_PATH,
            "serviceRunning": is_port_open(),
            "advancedSettings": reserve_web_app.load_settings()["advanced"],
        }

    def get_status(self):
        return {
            "serviceRunning": is_port_open(),
            "appUrl": APP_URL,
            "logPath": LOG_PATH,
        }

    def get_tasks(self):
        try:
            self.start_server()
            return {
                "ok": True,
                "tasks": reserve_web_app.task_manager.list_tasks(),
            }
        except Exception as exc:
            return {
                "ok": False,
                "message": str(exc),
                "tasks": [],
            }

    def stop_task(self, task_id: str):
        try:
            self.start_server()
            ok = reserve_web_app.task_manager.stop_task(task_id)
            if not ok:
                return {"ok": False, "message": "任务不存在。"}

            def remove_later():
                reserve_web_app.task_manager.remove_task(task_id)

            threading.Timer(3.0, remove_later).start()
            return {"ok": True, "message": "已请求停止任务，3 秒后将从列表中关闭。"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def remove_task(self, task_id: str):
        try:
            self.start_server()
            ok = reserve_web_app.task_manager.remove_task(task_id)
            return {
                "ok": ok,
                "message": "任务已关闭。" if ok else "任务不存在。",
            }
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def get_advanced_settings(self):
        return {
            "ok": True,
            "settings": reserve_web_app.load_settings()["advanced"],
            "settingsPath": reserve_web_app.SETTINGS_PATH,
        }

    def save_advanced_settings(self, settings: dict):
        try:
            advanced = reserve_web_app.save_advanced_settings(settings)
            return {
                "ok": True,
                "settings": advanced,
                "settingsPath": reserve_web_app.SETTINGS_PATH,
                "message": "高级参数设置已保存。",
            }
        except Exception as exc:
            return {
                "ok": False,
                "message": f"保存高级参数失败：{exc}",
            }

    def start_reservation(self):
        try:
            self.start_server()
            write_launcher_log("已在内置 WebView 中打开预约页面。")
            return {
                "ok": True,
                "url": APP_URL,
                "message": "预约服务已启动。",
                "serviceRunning": is_port_open(),
            }
        except Exception as exc:
            write_launcher_log(f"启动预约服务失败：{exc}")
            return {
                "ok": False,
                "url": APP_URL,
                "message": str(exc),
                "serviceRunning": is_port_open(),
            }

    def start_server(self):
        if is_port_open():
            return

        if self._server_thread and self._server_thread.is_alive():
            return

        def run_flask():
            try:
                write_launcher_log("正在启动本地预约服务。")
                reserve_web_app.app.run(
                    host=HOST,
                    port=PORT,
                    debug=False,
                    threaded=True,
                    use_reloader=False,
                )
            except Exception as exc:
                write_launcher_log(f"本地预约服务异常退出：{exc}")

        self._server_thread = threading.Thread(target=run_flask, daemon=True, name="reserve-web-server")
        self._server_thread.start()

        deadline = time.time() + 8
        while time.time() < deadline:
            if is_port_open():
                write_launcher_log("本地预约服务已启动。")
                return
            time.sleep(0.15)

        raise TimeoutError("本地预约服务启动超时，请查看运行日志。")

    def get_logs(self):
        try:
            with open(LOG_PATH, "r", encoding="utf-8") as f:
                content = f.read()
        except FileNotFoundError:
            content = ""
        except OSError as exc:
            content = f"读取日志失败：{exc}"

        return {
            "ok": True,
            "content": content,
            "tasks": reserve_web_app.task_manager.list_task_logs(),
            "logPath": LOG_PATH,
            "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def clear_logs(self):
        try:
            os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
            with open(LOG_PATH, "w", encoding="utf-8") as f:
                f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] 启动器 | 运行日志已清空。\n")
            write_launcher_log("运行日志已清空。")
            return {"ok": True, "message": "运行日志已清空。"}
        except OSError as exc:
            return {"ok": False, "message": f"清理日志失败：{exc}"}

    def request_close(self):
        self.schedule_close_dialog()
        return {"ok": True}

    def schedule_close_dialog(self):
        if not self._window or self._close_dialog_pending:
            return

        self._close_dialog_pending = True

        def show_dialog():
            try:
                if self._window:
                    self._window.evaluate_js("window.AppShell.showCloseDialog()")
            except Exception as exc:
                write_launcher_log(f"打开关闭确认弹窗失败：{exc}")
            finally:
                self._close_dialog_pending = False

        threading.Timer(0.05, show_dialog).start()

    def minimize_to_tray(self):
        write_launcher_log("窗口已最小化到托盘。")

        if self._window:
            self._window.hide()

        if pystray is None:
            write_launcher_log("当前环境缺少托盘组件，窗口已隐藏运行。")
            return {"ok": True, "message": "当前环境缺少托盘组件，窗口已隐藏运行。"}

        if self._tray_icon:
            return {"ok": True, "message": "程序已在托盘运行。"}

        image = self.create_tray_image()
        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", self.restore_from_tray),
            pystray.MenuItem("打开预约页", lambda: self.restore_from_tray(open_reservation=True)),
            pystray.MenuItem("退出程序", self.exit_from_tray),
        )
        self._tray_icon = pystray.Icon("reserve_web_app", image, APP_TITLE, menu)
        threading.Thread(target=self._tray_icon.run, daemon=True, name="reserve-tray").start()
        return {"ok": True, "message": "程序已最小化到托盘运行。"}

    def restore_from_tray(self, icon=None, item=None, open_reservation: bool = False):
        if self._tray_icon:
            self._tray_icon.stop()
            self._tray_icon = None

        if self._window:
            self._window.show()
            if open_reservation:
                self._window.evaluate_js("window.AppShell.openReservation()")

        write_launcher_log("已从托盘恢复主窗口。")

    def exit_from_tray(self, icon=None, item=None):
        self.exit_program()

    def exit_program(self):
        write_launcher_log("用户选择关闭程序并结束进程。")
        self._allow_close = True

        def force_exit():
            try:
                if self._tray_icon:
                    self._tray_icon.stop()
                    self._tray_icon = None
            except Exception as exc:
                write_launcher_log(f"停止托盘图标失败：{exc}")
            os._exit(0)

        if self._window:
            try:
                self._window.hide()
            except Exception as exc:
                write_launcher_log(f"隐藏窗口失败：{exc}")

        threading.Timer(0.15, force_exit).start()
        return {"ok": True}

    def create_tray_image(self):
        icon_path = get_icon_path()
        if Image is not None and icon_path.exists():
            try:
                return Image.open(icon_path)
            except Exception as exc:
                write_launcher_log(f"读取托盘图标失败，将使用默认图标：{exc}")

        image = Image.new("RGB", (64, 64), "#4f46e5")
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((8, 8, 56, 56), radius=12, fill="#f8fafc")
        draw.rectangle((18, 20, 46, 26), fill="#4f46e5")
        draw.rectangle((18, 32, 46, 38), fill="#4f46e5")
        draw.rectangle((18, 44, 36, 50), fill="#4f46e5")
        return image


def build_shell_html() -> str:
    return r"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>羽时约</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f7f8fb;
      --sidebar: #ffffff;
      --panel: #ffffff;
      --panel-soft: #f1f5f9;
      --text: #111827;
      --muted: #64748b;
      --border: #d9e1ea;
      --accent: #2563eb;
      --accent-soft: #dbeafe;
      --danger: #dc2626;
      --shadow: 0 18px 55px rgba(15, 23, 42, .10);
    }

    body.dark {
      color-scheme: dark;
      --bg: #0f1117;
      --sidebar: #151821;
      --panel: #1b1f2a;
      --panel-soft: #111827;
      --text: #e5e7eb;
      --muted: #94a3b8;
      --border: #2b3241;
      --accent: #7aa2ff;
      --accent-soft: rgba(122, 162, 255, .16);
      --danger: #fb7185;
      --shadow: 0 18px 60px rgba(0, 0, 0, .28);
    }

    * { box-sizing: border-box; }

    * {
      scrollbar-width: thin;
      scrollbar-color: var(--muted) transparent;
    }

    *::-webkit-scrollbar {
      width: 10px;
      height: 10px;
    }

    *::-webkit-scrollbar-thumb {
      background: var(--muted);
      border-radius: 999px;
      border: 3px solid transparent;
      background-clip: content-box;
    }

    *::-webkit-scrollbar-track {
      background: transparent;
    }

    html, body {
      width: 100%;
      height: 100%;
      margin: 0;
      overflow: hidden;
      font-family: "Microsoft YaHei UI", "Segoe UI", system-ui, sans-serif;
      background: var(--bg);
      color: var(--text);
      letter-spacing: 0;
    }

    .app {
      height: 100%;
      display: grid;
      grid-template-columns: 238px minmax(0, 1fr);
    }

    .sidebar {
      height: 100%;
      background: var(--sidebar);
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      padding: 18px 12px;
      gap: 14px;
    }

    .brand {
      padding: 4px 8px 14px;
      border-bottom: 1px solid var(--border);
    }

    .brand-title {
      font-size: 17px;
      font-weight: 700;
      margin-bottom: 6px;
    }

    .status {
      font-size: 12px;
      color: var(--muted);
      line-height: 1.5;
      overflow-wrap: anywhere;
    }

    .tabs {
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding-top: 4px;
    }

    .tab {
      width: 100%;
      border: 0;
      background: transparent;
      color: var(--muted);
      text-align: left;
      padding: 11px 12px;
      border-radius: 7px;
      font-size: 14px;
      cursor: pointer;
      transition: transform .12s ease, background .16s ease, color .16s ease, box-shadow .16s ease;
    }

    .tab:hover {
      background: var(--panel-soft);
      color: var(--text);
    }

    .tab.active {
      background: var(--accent-soft);
      color: var(--text);
      font-weight: 650;
    }

    .sidebar-footer {
      margin-top: auto;
      border-top: 1px solid var(--border);
      padding-top: 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .side-action {
      border: 1px solid var(--border);
      background: var(--panel);
      color: var(--text);
      border-radius: 7px;
      padding: 9px 10px;
      cursor: pointer;
      text-align: left;
      font-size: 13px;
      transition: transform .12s ease, background .16s ease, border-color .16s ease, box-shadow .16s ease;
    }

    .main {
      min-width: 0;
      height: 100%;
      display: flex;
      flex-direction: column;
    }

    .topbar {
      height: 58px;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 18px;
      background: var(--bg);
    }

    .top-actions {
      display: none;
      align-items: center;
      justify-content: flex-end;
      gap: 8px;
      flex-wrap: wrap;
    }

    .top-actions.show { display: flex; }

    .top-title {
      font-size: 15px;
      font-weight: 650;
    }

    .top-subtitle {
      color: var(--muted);
      font-size: 12px;
      margin-top: 2px;
    }

    .content {
      flex: 1;
      min-height: 0;
      padding: 16px;
      overflow: hidden;
    }

    .view {
      display: none;
      height: 100%;
    }

    .view.active { display: block; }

    .panel {
      height: 100%;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      box-shadow: var(--shadow);
      overflow: hidden;
    }

    .empty {
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      text-align: center;
      padding: 30px;
      color: var(--muted);
    }

    .empty strong {
      display: block;
      color: var(--text);
      margin-bottom: 8px;
      font-size: 18px;
    }

    iframe {
      width: 100%;
      height: 100%;
      border: 0;
      background: #fff;
    }

    .tool-panel {
      height: 100%;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .toolbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 14px;
      border-bottom: 1px solid var(--border);
      background: var(--panel);
    }

    .toolbar-actions {
      display: flex;
      gap: 8px;
      align-items: center;
    }

    .button {
      border: 1px solid var(--border);
      background: var(--panel);
      color: var(--text);
      border-radius: 7px;
      padding: 9px 12px;
      cursor: pointer;
      font-size: 13px;
      transition: transform .12s ease, background .16s ease, border-color .16s ease, box-shadow .16s ease, opacity .16s ease;
      will-change: transform;
    }

    .button:hover,
    .side-action:hover,
    .tab:hover {
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, .08);
    }

    .button:active,
    .side-action:active,
    .tab:active {
      transform: translateY(1px) scale(.975);
      box-shadow: inset 0 2px 8px rgba(0, 0, 0, .16);
    }

    .button.primary {
      background: var(--accent);
      border-color: var(--accent);
      color: white;
    }

    .button.danger {
      border-color: rgba(220, 38, 38, .35);
      color: var(--danger);
    }

    .button:disabled {
      opacity: .58;
      cursor: default;
    }

    .button:disabled:active {
      transform: none;
      box-shadow: none;
    }

    .task-list-panel {
      height: 100%;
      overflow: auto;
      padding: 14px;
      display: grid;
      align-content: start;
      gap: 12px;
    }

    .task-row {
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      background: var(--panel-soft);
      cursor: pointer;
    }

    .task-row.active { outline: 2px solid var(--accent); }

    .task-row-title {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      font-weight: 700;
      margin-bottom: 6px;
    }

    .task-row-meta {
      color: var(--muted);
      font-size: 12px;
      line-height: 1.5;
    }

    .logbox {
      flex: 1;
      min-height: 0;
      margin: 0;
      padding: 16px;
      overflow: auto;
      white-space: pre-wrap;
      background: var(--panel-soft);
      color: var(--text);
      font: 12px/1.6 Consolas, "Cascadia Mono", monospace;
    }

    .logs-grid {
      flex: 1;
      min-height: 0;
      padding: 12px;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      grid-auto-rows: minmax(220px, calc((100vh - 162px) / 2));
      gap: 12px;
      overflow: auto;
      scrollbar-gutter: stable;
    }

    .log-card {
      height: 100%;
      min-height: 0;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--panel-soft);
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    .log-card-head {
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: flex-start;
    }

    .log-card-title {
      font-size: 13px;
      font-weight: 700;
      color: var(--text);
      overflow-wrap: anywhere;
    }

    .log-card-meta {
      margin-top: 3px;
      font-size: 11px;
      line-height: 1.45;
      color: var(--muted);
    }

    .log-status {
      flex: 0 0 auto;
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 3px 8px;
      font-size: 11px;
      color: var(--muted);
      background: var(--panel);
    }

    .log-card-body {
      flex: 1;
      min-height: 0;
      max-height: 100%;
      margin: 0;
      padding: 10px 12px;
      overflow-y: scroll;
      overflow-x: auto;
      scrollbar-gutter: stable;
      white-space: pre-wrap;
      color: var(--text);
      font: 12px/1.55 Consolas, "Cascadia Mono", monospace;
    }

    .log-empty {
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--muted);
      text-align: center;
      padding: 20px;
      font-size: 13px;
    }

    .clear-wrap {
      height: 100%;
      padding: 24px;
      background: var(--panel);
    }

    .clear-card {
      max-width: 620px;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 20px;
      background: var(--panel);
    }

    .clear-card h2 {
      margin: 0 0 8px;
      font-size: 18px;
    }

    .clear-card p {
      margin: 0 0 18px;
      color: var(--muted);
      line-height: 1.7;
      font-size: 14px;
    }

    .settings-wrap {
      height: 100%;
      overflow: auto;
      padding: 18px;
      background: var(--panel);
    }

    .settings-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(280px, 360px);
      gap: 14px;
      align-items: start;
    }

    .settings-card {
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--panel);
      padding: 16px;
    }

    .settings-card h2 {
      margin: 0 0 8px;
      font-size: 16px;
    }

    .settings-note {
      margin: 0 0 14px;
      color: var(--muted);
      line-height: 1.6;
      font-size: 13px;
    }

    .field {
      display: flex;
      flex-direction: column;
      gap: 7px;
      margin-bottom: 12px;
      font-size: 13px;
      color: var(--muted);
    }

    .field input,
    .field select {
      width: 100%;
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 10px 11px;
      background: var(--panel-soft);
      color: var(--text);
      outline: none;
      font: inherit;
    }

    .place-settings {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 8px;
      margin-bottom: 12px;
    }

    .place-settings label {
      display: flex;
      align-items: center;
      gap: 7px;
      padding: 10px;
      border: 1px solid var(--border);
      border-radius: 7px;
      background: var(--panel-soft);
      color: var(--text);
      font-size: 13px;
      min-width: 0;
    }

    .settings-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
    }

    .settings-path {
      margin-top: 12px;
      color: var(--muted);
      font-size: 12px;
      line-height: 1.5;
      overflow-wrap: anywhere;
    }

    .toast {
      position: fixed;
      right: 18px;
      bottom: 18px;
      max-width: 420px;
      padding: 12px 14px;
      border-radius: 8px;
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      box-shadow: var(--shadow);
      display: none;
      z-index: 20;
      font-size: 13px;
    }

    .toast.show { display: block; }

    .modal-mask {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, .38);
      display: none;
      align-items: center;
      justify-content: center;
      z-index: 30;
    }

    .modal-mask.show { display: flex; }

    .modal {
      width: min(420px, calc(100vw - 40px));
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      box-shadow: var(--shadow);
      padding: 18px;
    }

    .modal h2 {
      margin: 0 0 8px;
      font-size: 17px;
    }

    .modal p {
      margin: 0 0 16px;
      color: var(--muted);
      line-height: 1.6;
      font-size: 13px;
    }

    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 8px;
      flex-wrap: wrap;
    }
  </style>
</head>
<body class="dark">
  <div class="app">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-title">羽时约</div>
        <div class="status" id="serviceStatus">本地服务未启动</div>
      </div>

      <nav class="tabs">
        <button class="tab" data-tab="reserve">预定场地</button>
        <button class="tab" data-tab="tasks">任务列表</button>
        <button class="tab" data-tab="advanced">高级参数设置</button>
        <button class="tab" data-tab="logs">查看运行日志</button>
        <button class="tab" data-tab="clear">清理运行日志</button>
      </nav>

      <div class="sidebar-footer">
        <button class="side-action" id="themeBtn">切换浅色主题</button>
        <button class="side-action" id="closeBtn">关闭窗口</button>
      </div>
    </aside>

    <main class="main">
      <header class="topbar">
        <div>
          <div class="top-title" id="viewTitle">请选择左侧功能</div>
          <div class="top-subtitle" id="viewSubtitle">预约服务会在点击“预定场地”后启动。</div>
        </div>
        <div class="top-actions" id="reserveActions">
          <button class="button" id="checkWxkeyTopBtn">检查密钥</button>
          <button class="button primary" id="startTaskTopBtn">启动任务</button>
        </div>
        <div class="top-actions" id="taskActions">
          <button class="button" id="refreshTasksTopBtn">刷新任务列表</button>
          <button class="button danger" id="stopTaskTopBtn">停止当前任务</button>
        </div>
      </header>

      <section class="content">
        <div class="view active" id="view-welcome">
          <div class="panel">
            <div class="empty">
              <div>
                <strong>选择一个标签页开始</strong>
                <div>左侧是垂直标签页，右侧会显示对应功能。</div>
              </div>
            </div>
          </div>
        </div>

        <div class="view" id="view-reserve">
          <div class="panel" id="reservePanel">
            <div class="empty" id="reserveLoading">
              <div>
                <strong>正在启动本地预约服务</strong>
                <div>服务启动后，预约页面会自动嵌入到这里。</div>
              </div>
            </div>
            <iframe id="reservationFrame" title="预约页面"></iframe>
          </div>
        </div>

        <div class="view" id="view-tasks">
          <div class="panel">
            <div class="task-list-panel" id="taskListPanel">
              <div class="top-subtitle">暂无任务。点击“刷新任务列表”查看。</div>
            </div>
          </div>
        </div>

        <div class="view" id="view-advanced">
          <div class="panel">
            <div class="settings-wrap">
              <div class="settings-grid">
                <div class="settings-card">
                  <h2>场地优先级</h2>
                  <p class="settings-note">为每个场馆分别设置可用场地和尝试顺序。预约页面会自动读取这里保存的参数。</p>

                  <label class="field">
                    场馆
                    <select id="settingsHall">
                      <option value="A">副馆 A</option>
                      <option value="Y">主馆 Y</option>
                      <option value="G">古镇口 G</option>
                    </select>
                  </label>

                  <div class="place-settings" id="settingsPlaces"></div>

                  <label class="field">
                    优先级顺序
                    <input id="settingsPriority" type="text" placeholder="例如：1,2,3,4,5,6,7">
                  </label>

                  <div class="settings-actions">
                    <button class="button" id="settingsApplyDefaultBtn">恢复当前场馆默认</button>
                    <button class="button primary" id="settingsSaveBtn">保存设置</button>
                  </div>
                </div>

                <div class="settings-card">
                  <h2>高级参数</h2>
                  <p class="settings-note">这些参数会影响检查 wxkey 和正式预约任务。</p>

                  <label class="field">
                    请求超时 / 秒
                    <input id="settingsRequestTimeout" type="number" min="1" max="30" step="1">
                  </label>

                  <label class="field">
                    轮询间隔 / ms
                    <input id="settingsPollInterval" type="number" min="50" max="5000" step="50">
                  </label>

                  <label class="field">
                    最多等待 / 秒
                    <input id="settingsMaxWait" type="number" min="5" max="600" step="1">
                  </label>

                  <div class="settings-path" id="settingsPath">配置文件：-</div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="view" id="view-logs">
          <div class="panel tool-panel">
            <div class="toolbar">
              <div>
                <div class="top-title">任务运行日志</div>
                <div class="top-subtitle" id="logMeta">日志尚未加载</div>
              </div>
              <div class="toolbar-actions">
                <button class="button" id="refreshLogsBtn">刷新</button>
              </div>
            </div>
            <div class="logs-grid" id="logGroups">
              <div class="log-empty">暂无任务日志。</div>
            </div>
          </div>
        </div>

        <div class="view" id="view-clear">
          <div class="panel">
            <div class="clear-wrap">
              <div class="clear-card">
                <h2>清理运行日志</h2>
                <p id="clearPath">将清空运行日志文件。这个操作只影响日志，不会删除预约脚本或任务配置。</p>
                <button class="button danger" id="clearLogsBtn">清空日志</button>
              </div>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>

  <div class="toast" id="toast"></div>

  <div class="modal-mask" id="closeModal">
    <div class="modal">
      <h2>关闭程序</h2>
      <p>请选择关闭窗口后的处理方式。</p>
      <div class="modal-actions">
        <button class="button" id="cancelCloseBtn">取消</button>
        <button class="button" id="trayBtn">最小化到托盘运行</button>
        <button class="button danger" id="exitBtn">关闭程序并结束进程</button>
      </div>
    </div>
  </div>

  <script>
    function safeStorageGet(key, fallback) {
      try {
        return localStorage.getItem(key) || fallback;
      } catch (e) {
        return fallback;
      }
    }

    function safeStorageSet(key, value) {
      try {
        localStorage.setItem(key, value);
      } catch (e) {}
    }

    const AppShell = {
      activeTab: null,
      reservationLoaded: false,
      bridgeReady: false,
      selectedTaskId: null,
      removalTimers: {},
      advancedSettings: null,
      settingsPath: "",
      currentSettingsHall: "A",
      advancedSaveTimer: null,
      defaultPriority: {
        Y: [4, 5],
        A: [1, 2, 3, 4, 5, 6, 7],
        G: [2, 3, 4, 5, 6, 7, 8, 1]
      },
      currentTheme: safeStorageGet("reserve-theme", "dark"),

      async init() {
        try {
          document.body.classList.toggle("dark", this.currentTheme === "dark");
          this.updateThemeButton();
          this.bindEvents();

          await this.waitForBridge();
          this.bridgeReady = true;
          const state = await pywebview.api.get_initial_state();
          document.getElementById("clearPath").textContent = `将清空运行日志文件：${state.logPath}`;
          this.advancedSettings = state.advancedSettings;
          this.settingsPath = state.settingsPath || "";
          this.renderAdvancedSettings();
          this.renderStatus(state.serviceRunning, state.appUrl);
          this.refreshStatusLoop();
        } catch (e) {
          this.toast(`启动器初始化异常：${e.message || e}`);
        }
      },

      waitForBridge() {
        if (window.pywebview && pywebview.api) return Promise.resolve();
        return new Promise(resolve => {
          const done = () => resolve();
          window.addEventListener("pywebviewready", done, {once: true});
          setTimeout(done, 3000);
        });
      },

      bindEvents() {
        document.querySelectorAll(".tab").forEach(btn => {
          btn.addEventListener("click", () => this.openTab(btn.dataset.tab));
        });
        document.getElementById("themeBtn").addEventListener("click", () => this.toggleTheme());
        document.getElementById("closeBtn").addEventListener("click", () => this.showCloseDialog());
        document.getElementById("checkWxkeyTopBtn").addEventListener("click", () => this.sendReserveAction("check-wxkey"));
        document.getElementById("startTaskTopBtn").addEventListener("click", () => this.sendReserveAction("start-task"));
        document.getElementById("refreshTasksTopBtn").addEventListener("click", () => this.loadTasks());
        document.getElementById("stopTaskTopBtn").addEventListener("click", () => this.stopSelectedTask());
        document.getElementById("refreshLogsBtn").addEventListener("click", () => this.loadLogs());
        document.getElementById("clearLogsBtn").addEventListener("click", () => this.clearLogs());
        document.getElementById("settingsHall").addEventListener("change", () => this.switchSettingsHall());
        document.getElementById("settingsPriority").addEventListener("input", () => this.scheduleAdvancedAutoSave());
        document.getElementById("settingsRequestTimeout").addEventListener("input", () => this.scheduleAdvancedAutoSave());
        document.getElementById("settingsPollInterval").addEventListener("input", () => this.scheduleAdvancedAutoSave());
        document.getElementById("settingsMaxWait").addEventListener("input", () => this.scheduleAdvancedAutoSave());
        document.getElementById("settingsApplyDefaultBtn").addEventListener("click", () => this.applyDefaultHallSettings());
        document.getElementById("settingsSaveBtn").addEventListener("click", () => this.saveAdvancedSettings());
        document.getElementById("cancelCloseBtn").addEventListener("click", () => this.hideCloseDialog());
        document.getElementById("trayBtn").addEventListener("click", () => this.minimizeToTray());
        document.getElementById("exitBtn").addEventListener("click", () => this.exitProgram());
        window.addEventListener("message", (event) => {
          const msg = event.data || {};
          if (msg.source === "reserve-ui" && msg.type === "tasks-updated") {
            this.selectedTaskId = msg.taskId || this.selectedTaskId;
            if (this.activeTab === "tasks") this.loadTasks();
          }
        });
      },

      async openTab(tab) {
        this.activeTab = tab;
        document.querySelectorAll(".tab").forEach(btn => {
          btn.classList.toggle("active", btn.dataset.tab === tab);
        });
        document.querySelectorAll(".view").forEach(view => view.classList.remove("active"));
        document.getElementById(`view-${tab}`).classList.add("active");
        this.renderTopActions(tab);

        if (tab === "reserve") {
          this.setTitle("预定场地", "本地预约页面嵌入在当前窗口中。");
          this.openReservation();
        } else if (tab === "tasks") {
          this.setTitle("任务列表", "查看正在进行和已完成的预约任务。");
          await this.loadTasks();
        } else if (tab === "advanced") {
          this.setTitle("高级参数设置", "场地优先级和运行参数会自动保存到配置文件。");
          await this.loadAdvancedSettings();
        } else if (tab === "logs") {
          this.setTitle("查看运行日志", "查看启动器和预约任务写入的运行日志。");
          this.loadLogs();
        } else if (tab === "clear") {
          this.setTitle("清理运行日志", "清空日志文件，保留程序和预约逻辑。");
        }
      },

      async openReservation() {
        const loading = document.getElementById("reserveLoading");
        const frame = document.getElementById("reservationFrame");
        if (this.reservationLoaded) return;

        if (!this.ensureBridge()) return;
        loading.style.display = "flex";
        frame.style.display = "none";
        this.toast("正在启动本地预约服务...");

        const result = await this.callApi("start_reservation");
        this.renderStatus(result.serviceRunning, result.url);

        if (!result.ok) {
          loading.innerHTML = `<div><strong>启动失败</strong><div>${result.message}</div></div>`;
          this.toast(result.message);
          return;
        }

        frame.onload = () => {
          loading.style.display = "none";
          frame.style.display = "block";
        };
        frame.src = result.url;
        this.reservationLoaded = true;
      },

      renderTopActions(tab) {
        document.getElementById("reserveActions").classList.toggle("show", tab === "reserve");
        document.getElementById("taskActions").classList.toggle("show", tab === "tasks");
      },

      sendReserveAction(action) {
        const frame = document.getElementById("reservationFrame");
        if (!this.reservationLoaded || !frame.contentWindow) {
          this.toast("请先打开预定场地页面。");
          return;
        }
        frame.contentWindow.postMessage({source: "reserve-shell", action}, "*");
      },

      async loadTasks() {
        if (!this.ensureBridge()) return;
        const result = await this.callApi("get_tasks");
        const panel = document.getElementById("taskListPanel");
        if (!result.ok) {
          panel.innerHTML = `<div class="top-subtitle">${result.message || "读取任务失败"}</div>`;
          return;
        }
        const tasks = result.tasks || [];
        if (!tasks.length) {
          panel.innerHTML = `<div class="top-subtitle">暂无任务。</div>`;
          return;
        }
        panel.innerHTML = "";
        for (const task of tasks) {
          const cfg = task.config || {};
          const order = cfg.require?.order || {};
          const selected = Object.entries(order).filter(([_, v]) => Number(v) > 0);
          const timeText = selected.slice(0, 4).map(([k, v]) => `${k}×${v}`).join("，") + (selected.length > 4 ? "..." : "");
          const batchText = cfg.batch_id ? `批次：${cfg.batch_id}<br>` : "";
          const item = document.createElement("div");
          item.className = "task-row" + (task.id === this.selectedTaskId ? " active" : "");
          item.innerHTML = `
            <div class="task-row-title">
              <span>${task.id}</span>
              <span>${task.status}</span>
            </div>
            <div class="task-row-meta">
              ${batchText}
              ${task.created_at || ""}<br>
              ${cfg.hall_name || cfg.require?.hall || ""} · ${cfg.orderdate || ""}<br>
              ${timeText || "无时间段"}
            </div>
          `;
          item.addEventListener("click", () => {
            this.selectedTaskId = task.id;
            this.loadTasks();
          });
          panel.appendChild(item);
        }
      },

      async stopSelectedTask() {
        if (!this.selectedTaskId) {
          this.toast("请先选择一个任务。");
          return;
        }
        const stoppedTaskId = this.selectedTaskId;
        const result = await this.callApi("stop_task", this.selectedTaskId);
        this.toast(result.message || (result.ok ? "已请求停止任务。" : "停止失败。"));
        await this.loadTasks();
        if (result.ok) {
          clearTimeout(this.removalTimers[stoppedTaskId]);
          this.removalTimers[stoppedTaskId] = setTimeout(async () => {
            if (this.selectedTaskId === stoppedTaskId) this.selectedTaskId = null;
            await this.loadTasks();
            if (this.activeTab === "logs") await this.loadLogs();
          }, 3200);
        }
      },

      async loadLogs() {
        if (!this.ensureBridge()) return;
        const result = await this.callApi("get_logs");
        const groups = document.getElementById("logGroups");
        const tasks = result.tasks || [];
        groups.innerHTML = "";

        if (!tasks.length) {
          const fallback = (result.content || "").trim();
          if (!fallback) {
            groups.innerHTML = `<div class="log-empty">暂无任务日志。</div>`;
          } else {
            groups.appendChild(this.createLogCard({
              id: "系统日志",
              status: "log",
              created_at: "",
              config: {hall_name: "启动器", orderdate: ""},
              logs: fallback.split(/\r?\n/)
            }));
          }
        } else {
          for (const task of tasks) {
            groups.appendChild(this.createLogCard(task));
          }
        }

        groups.querySelectorAll(".log-card-body").forEach(el => {
          el.scrollTop = el.scrollHeight;
        });
        document.getElementById("logMeta").textContent = `${result.logPath} · ${result.updatedAt}`;
      },

      createLogCard(task) {
        const cfg = task.config || {};
        const order = cfg.require?.order || {};
        const selected = Object.entries(order).filter(([_, v]) => Number(v) > 0);
        const timeText = cfg.time_slot
          ? `${cfg.time_slot}×${cfg.time_slot_count || 1}`
          : selected.map(([slot, count]) => `${slot}×${count}`).join("，");
        const batchText = cfg.batch_id ? `批次：${cfg.batch_id}` : "";
        const meta = [cfg.hall_name || cfg.require?.hall || "", cfg.orderdate || "", timeText, batchText]
          .filter(Boolean)
          .join(" · ");
        const logs = (task.logs || []).length ? task.logs.join("\n") : "暂无日志。";

        const card = document.createElement("article");
        card.className = "log-card";
        card.innerHTML = `
          <div class="log-card-head">
            <div>
              <div class="log-card-title">${this.escapeHtml(task.id || "任务")}</div>
              <div class="log-card-meta">${this.escapeHtml(task.created_at || "")}${meta ? "<br>" + this.escapeHtml(meta) : ""}</div>
            </div>
            <div class="log-status">${this.escapeHtml(task.status || "")}</div>
          </div>
          <pre class="log-card-body">${this.escapeHtml(logs)}</pre>
        `;
        return card;
      },

      escapeHtml(value) {
        return String(value ?? "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;")
          .replace(/'/g, "&#39;");
      },

      async clearLogs() {
        if (!confirm("确定要清空所有运行日志吗？")) return;
        if (!this.ensureBridge()) return;
        const result = await this.callApi("clear_logs");
        this.toast(result.message);
        if (this.activeTab === "logs") await this.loadLogs();
      },

      defaultAdvancedSettings() {
        const byHall = {};
        Object.entries(this.defaultPriority).forEach(([hall, places]) => {
          byHall[hall] = {
            selected_places: [...places],
            priority: [...places],
          };
        });
        return {
          by_hall: byHall,
          request_timeout: 3,
          poll_interval_ms: 100,
          max_wait_available_seconds: 30,
        };
      },

      async loadAdvancedSettings() {
        if (!this.ensureBridge()) {
          this.advancedSettings = this.advancedSettings || this.defaultAdvancedSettings();
          this.renderAdvancedSettings();
          return;
        }
        const result = await this.callApi("get_advanced_settings");
        if (!result.ok) {
          this.toast(result.message || "读取高级参数失败");
          return;
        }
        this.advancedSettings = result.settings;
        this.settingsPath = result.settingsPath || "";
        this.renderAdvancedSettings();
      },

      renderAdvancedSettings() {
        const settings = this.advancedSettings || this.defaultAdvancedSettings();
        const hallEl = document.getElementById("settingsHall");
        const hall = hallEl.value || this.currentSettingsHall || "A";
        hallEl.value = hall;
        this.currentSettingsHall = hall;
        const hallSettings = settings.by_hall?.[hall] || {
          selected_places: [...this.defaultPriority[hall]],
          priority: [...this.defaultPriority[hall]],
        };

        const placesEl = document.getElementById("settingsPlaces");
        placesEl.innerHTML = "";
        for (let i = 1; i <= 8; i++) {
          const label = document.createElement("label");
          label.innerHTML = `
            <input type="checkbox" class="settings-place" data-place="${i}" ${hallSettings.selected_places.includes(i) ? "checked" : ""}>
            <span>${i} 号场</span>
          `;
          const cb = label.querySelector("input");
          cb.addEventListener("change", () => {
            this.syncPriorityToSelectedPlaces();
            this.scheduleAdvancedAutoSave();
          });
          placesEl.appendChild(label);
        }

        document.getElementById("settingsPriority").value = (hallSettings.priority || []).join(",");
        document.getElementById("settingsRequestTimeout").value = settings.request_timeout ?? 3;
        document.getElementById("settingsPollInterval").value = settings.poll_interval_ms ?? 100;
        document.getElementById("settingsMaxWait").value = settings.max_wait_available_seconds ?? 30;
        document.getElementById("settingsPath").textContent = `配置文件：${this.settingsPath || "保存后生成"}`;
      },

      collectAdvancedForm(hallOverride = null) {
        const settings = JSON.parse(JSON.stringify(this.advancedSettings || this.defaultAdvancedSettings()));
        const hall = hallOverride || document.getElementById("settingsHall").value || "A";
        const selectedPlaces = Array.from(document.querySelectorAll(".settings-place"))
          .filter(cb => cb.checked)
          .map(cb => Number(cb.dataset.place));

        let priority = document.getElementById("settingsPriority").value
          .split(",")
          .map(x => Number(x.trim()))
          .filter(x => Number.isInteger(x) && selectedPlaces.includes(x));

        for (const place of selectedPlaces) {
          if (!priority.includes(place)) priority.push(place);
        }

        settings.by_hall = settings.by_hall || {};
        settings.by_hall[hall] = {
          selected_places: selectedPlaces,
          priority,
        };
        settings.request_timeout = Number(document.getElementById("settingsRequestTimeout").value || 3);
        settings.poll_interval_ms = Number(document.getElementById("settingsPollInterval").value || 100);
        settings.max_wait_available_seconds = Number(document.getElementById("settingsMaxWait").value || 30);
        return settings;
      },

      commitCurrentAdvancedForm(hallOverride = null) {
        this.advancedSettings = this.collectAdvancedForm(hallOverride || this.currentSettingsHall);
        return this.advancedSettings;
      },

      switchSettingsHall() {
        this.commitCurrentAdvancedForm(this.currentSettingsHall);
        this.currentSettingsHall = document.getElementById("settingsHall").value || "A";
        this.renderAdvancedSettings();
        this.scheduleAdvancedAutoSave();
      },

      syncPriorityToSelectedPlaces() {
        if (!this.advancedSettings) this.advancedSettings = this.defaultAdvancedSettings();
        const hall = document.getElementById("settingsHall").value || "A";
        const settings = this.collectAdvancedForm(hall);
        this.advancedSettings = settings;
        document.getElementById("settingsPriority").value = settings.by_hall[hall].priority.join(",");
      },

      applyDefaultHallSettings() {
        if (!this.advancedSettings) this.advancedSettings = this.defaultAdvancedSettings();
        const hall = document.getElementById("settingsHall").value || "A";
        this.advancedSettings.by_hall[hall] = {
          selected_places: [...this.defaultPriority[hall]],
          priority: [...this.defaultPriority[hall]],
        };
        this.renderAdvancedSettings();
        this.scheduleAdvancedAutoSave();
      },

      scheduleAdvancedAutoSave() {
        clearTimeout(this.advancedSaveTimer);
        this.advancedSaveTimer = setTimeout(() => this.saveAdvancedSettings(true), 900);
      },

      async saveAdvancedSettings(silent = false) {
        if (!this.ensureBridge()) return;
        const settings = this.commitCurrentAdvancedForm();
        const hall = document.getElementById("settingsHall").value || "A";

        if ((settings.by_hall[hall].selected_places || []).length === 0) {
          if (!silent) this.toast("请至少选择一个场地。");
          return;
        }
        if (settings.request_timeout <= 0 || settings.poll_interval_ms < 50 || settings.max_wait_available_seconds <= 0) {
          if (!silent) this.toast("请检查高级参数的数值范围。");
          return;
        }

        const result = await this.callApi("save_advanced_settings", settings);
        if (result.ok) {
          this.advancedSettings = result.settings;
          this.settingsPath = result.settingsPath || this.settingsPath;
          if (!silent) {
            this.renderAdvancedSettings();
            this.toast(result.message || "高级参数设置已保存。");
          }
        } else if (!silent) {
          this.toast(result.message || "保存高级参数失败。");
        }
      },

      async refreshStatusLoop() {
        try {
          if (!this.bridgeReady) return;
          const status = await this.callApi("get_status");
          this.renderStatus(status.serviceRunning, status.appUrl);
        } catch (e) {}
        setTimeout(() => this.refreshStatusLoop(), 3000);
      },

      renderStatus(running, url) {
        const text = running ? `本地服务运行中：${url}` : "本地服务未启动";
        document.getElementById("serviceStatus").textContent = text;
      },

      setTitle(title, subtitle) {
        document.getElementById("viewTitle").textContent = title;
        document.getElementById("viewSubtitle").textContent = subtitle;
      },

      toggleTheme() {
        this.currentTheme = this.currentTheme === "dark" ? "light" : "dark";
        safeStorageSet("reserve-theme", this.currentTheme);
        document.body.classList.toggle("dark", this.currentTheme === "dark");
        this.updateThemeButton();
      },

      updateThemeButton() {
        document.getElementById("themeBtn").textContent =
          this.currentTheme === "dark" ? "切换浅色主题" : "切换深色主题";
      },

      showCloseDialog() {
        document.getElementById("closeModal").classList.add("show");
      },

      hideCloseDialog() {
        document.getElementById("closeModal").classList.remove("show");
      },

      async minimizeToTray() {
        this.hideCloseDialog();
        if (!this.ensureBridge()) return;
        const result = await this.callApi("minimize_to_tray");
        if (result && result.message) this.toast(result.message);
      },

      async exitProgram() {
        this.hideCloseDialog();
        if (!this.ensureBridge()) return;
        await this.callApi("exit_program");
      },

      ensureBridge() {
        if (window.pywebview && pywebview.api) {
          this.bridgeReady = true;
          return true;
        }
        this.toast("内置 WebView 桥接尚未就绪，请稍等一秒后重试。");
        return false;
      },

      async callApi(method, ...args) {
        try {
          return await pywebview.api[method](...args);
        } catch (e) {
          this.toast(`调用失败：${e.message || e}`);
          throw e;
        }
      },

      toast(message) {
        const el = document.getElementById("toast");
        el.textContent = message;
        el.classList.add("show");
        clearTimeout(this.toastTimer);
        this.toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
      }
    };

    window.AppShell = AppShell;
    window.addEventListener("DOMContentLoaded", () => AppShell.init());
  </script>
</body>
</html>
"""


def main():
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    license_result = check_license_before_start()
    if not license_result["ok"]:
        write_launcher_log(f"授权检查失败：{license_result.get('reason')}")
        show_license_error(license_result)
        return

    payload = license_result.get("payload") or {}
    write_launcher_log(
        f"授权检查通过：{payload.get('licensee', '-')}, 到期日 {payload.get('expires_at', '-')}"
    )

    api = LauncherApi()
    window = webview.create_window(
        APP_TITLE,
        html=build_shell_html(),
        js_api=api,
        width=1280,
        height=820,
        min_size=(980, 640),
        background_color="#0f1117",
        text_select=True,
    )
    api.bind_window(window)

    def on_closing():
        if api._allow_close:
            return True
        api.schedule_close_dialog()
        return False

    window.events.closing += on_closing
    write_launcher_log("WebView 启动器窗口已打开。")
    webview.start(gui="edgechromium", debug=False, private_mode=False)


if __name__ == "__main__":
    main()
