
"""
本地 Web 版场地自动预约控制台

运行方式：
1. pip install flask requests
2. python reserve_web_app.py
3. 浏览器打开：http://127.0.0.1:5000

说明：
- 浏览器只负责 UI。
- 真正访问预约服务器的是本地 Python 后端 requests，因此不会遇到浏览器 CORS 限制。
- 支持同时创建多个任务，每个任务独立线程、独立日志、独立停止。
- 正式预约时不会强制执行 check_wxkey()，建议提前在页面里点击“检查 wxkey”。
- 到点后获取场地 GET 超时会继续重试，直到超过“最多等待”时间。
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import threading
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pprint import pformat
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import requests
from flask import Flask, jsonify, request, send_from_directory
from requests.exceptions import RequestException, Timeout


def get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_log_path() -> str:
    log_dir = os.environ.get("RESERVE_WEB_APP_LOG_DIR") or os.path.join(get_app_dir(), "log")
    try:
        os.makedirs(log_dir, exist_ok=True)
    except OSError:
        log_dir = os.path.join(os.path.expanduser("~"), "reserve_web_app_logs")
        os.makedirs(log_dir, exist_ok=True)

    today = datetime.datetime.now().strftime("%Y-%m-%d")
    index = 1
    while True:
        path = os.path.join(log_dir, f"{today}-{index}.log")
        if not os.path.exists(path):
            return path
        index += 1


RUN_LOG_PATH = get_log_path()
RUN_LOG_LOCK = threading.Lock()


def append_run_log(message: str):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
    with RUN_LOG_LOCK:
        with open(RUN_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")


TIME_SLOTS = [
    "8:00-8:30",
    "8:30-9:00",
    "9:00-9:30",
    "9:30-10:00",
    "10:00-11:00",
    "11:00-12:00",
    "12:00-13:00",
    "13:00-14:00",
    "14:00-15:00",
    "15:00-16:00",
    "16:00-17:00",
    "17:00-18:00",
    "18:00-19:00",
    "19:00-20:00",
    "20:00-21:00",
]

HALLS = {
    "副馆 A": "A",
    "主馆 Y": "Y",
    "古镇口 G": "G",
}

HALL_NAMES = {value: key for key, value in HALLS.items()}

DEFAULT_PRIORITY = {
    "Y": [4, 5],
    "A": [1, 2, 3, 4, 5, 6, 7],
    "G": [2, 3, 4, 5, 6, 7, 8, 1],
}


SETTINGS_PATH = os.path.join(get_app_dir(), "reserve_settings.json")
SETTINGS_LOCK = threading.Lock()
UI_DIST_DIR = os.path.join(get_app_dir(), "ui_dist")
SOURCE_UI_DIST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_dist")


def default_advanced_settings() -> dict:
    return {
        "by_hall": {
            hall: {
                "selected_places": places.copy(),
                "priority": places.copy(),
            }
            for hall, places in DEFAULT_PRIORITY.items()
        },
        "request_timeout": 3,
        "poll_interval_ms": 100,
        "max_wait_available_seconds": 30,
    }


def normalize_advanced_settings(raw: dict | None) -> dict:
    raw = raw or {}
    defaults = default_advanced_settings()
    by_hall = raw.get("by_hall") or {}

    normalized = {
        "by_hall": {},
        "request_timeout": float(raw.get("request_timeout", defaults["request_timeout"]) or defaults["request_timeout"]),
        "poll_interval_ms": float(raw.get("poll_interval_ms", defaults["poll_interval_ms"]) or defaults["poll_interval_ms"]),
        "max_wait_available_seconds": float(
            raw.get("max_wait_available_seconds", defaults["max_wait_available_seconds"])
            or defaults["max_wait_available_seconds"]
        ),
    }

    for hall, fallback in DEFAULT_PRIORITY.items():
        hall_raw = by_hall.get(hall) or {}
        selected = [
            int(x)
            for x in hall_raw.get("selected_places", fallback)
            if str(x).isdigit() and 1 <= int(x) <= 8
        ]
        if not selected:
            selected = fallback.copy()

        priority = [
            int(x)
            for x in hall_raw.get("priority", selected)
            if str(x).isdigit() and int(x) in selected
        ]
        for place in selected:
            if place not in priority:
                priority.append(place)

        normalized["by_hall"][hall] = {
            "selected_places": selected,
            "priority": priority,
        }

    if normalized["request_timeout"] <= 0:
        normalized["request_timeout"] = defaults["request_timeout"]
    if normalized["poll_interval_ms"] < 50:
        normalized["poll_interval_ms"] = defaults["poll_interval_ms"]
    if normalized["max_wait_available_seconds"] <= 0:
        normalized["max_wait_available_seconds"] = defaults["max_wait_available_seconds"]

    return normalized


def load_settings() -> dict:
    with SETTINGS_LOCK:
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            raw = {}

    return {
        "version": 1,
        "advanced": normalize_advanced_settings(raw.get("advanced") if isinstance(raw, dict) else None),
    }


def save_advanced_settings(advanced: dict) -> dict:
    normalized = normalize_advanced_settings(advanced)
    settings = {
        "version": 1,
        "advanced": normalized,
    }
    with SETTINGS_LOCK:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    append_run_log(f"高级参数设置已保存：{SETTINGS_PATH}")
    return normalized


def normalize_wxkey(raw_text: str) -> str:
    """
    自动提取 wxkey。

    支持：
    1. 直接输入 wxkey。
    2. 粘贴完整链接：
       http://26501.koksoft.com/weixinordernewv7.aspx?wxkey=xxx&lxbh=A&orderdate=2026-05-27
    """

    text = (raw_text or "").strip()
    if not text:
        return ""

    if "wxkey=" not in text:
        return text

    parsed = urlparse(text)
    query = parsed.query

    if query:
        query_dict = parse_qs(query)
        wxkey_values = query_dict.get("wxkey")
        if wxkey_values and wxkey_values[0].strip():
            return wxkey_values[0].strip()

    after_wxkey = text.split("wxkey=", 1)[1]
    return after_wxkey.split("&", 1)[0].strip()


class StopRequested(Exception):
    """用户停止任务。"""


class Reserve:
    def __init__(
        self,
        require: dict,
        runtime: datetime.datetime,
        wxkey: str,
        priority: list[int],
        request_timeout: float = 3.0,
        poll_interval: float = 0.2,
        max_wait_available_seconds: float = 20.0,
        logger=None,
        stop_checker=None,
    ):
        self.session_requests = requests.Session()
        self.session_requests.trust_env = False

        self.require = require
        self.runtime = runtime
        self.wxkey = wxkey
        self.priority = priority

        self.request_timeout = request_timeout
        self.poll_interval = poll_interval
        self.max_wait_available_seconds = max_wait_available_seconds

        self.logger = logger or print
        self.stop_checker = stop_checker or (lambda: False)

        self.hall = require["hall"]
        self.order = defaultdict(int, require["order"])

        if self.hall not in DEFAULT_PRIORITY:
            raise ValueError(f"未知场馆类型：{self.hall}，应为 Y / A / G")

        if not self.priority:
            raise ValueError("请至少选择一个场地。")

        self.orderdate = (
            self.runtime + datetime.timedelta(days=1)
        ).strftime("%Y-%m-%d")

        self.getform_url = (
            "http://26501.koksoft.com/GetForm.aspx"
            f"?datatype=viewchangdi4weixinv"
            f"&pagesize=0"
            f"&pagenum=0"
            f"&searchparam=orderdate%3D{self.orderdate}%7Clxbh%3D{self.hall}"
            f"&wxkey={self.wxkey}"
        )

        self.operate_url = (
            "http://26501.koksoft.com/weixinordernewv7.aspx"
            f"?wxkey={self.wxkey}"
            f"&lxbh={self.hall}"
            f"&orderdate={self.orderdate}"
        )

        self.submit_url = "http://26501.koksoft.com/HomefuntionV2json.aspx"

        self.headers = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "zh-CN,zh;q=0.9,ko;q=0.8,en;q=0.7",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Host": "26501.koksoft.com",
            "Origin": "http://26501.koksoft.com",
            "Pragma": "no-cache",
            "Referer": self.operate_url,
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "X-Requested-With": "XMLHttpRequest",
        }

    def log(self, message: str):
        self.logger(str(message))

    def check_stop(self):
        if self.stop_checker():
            raise StopRequested("用户已停止任务。")

    def waiting_runtime(self):
        """
        等待到 runtime。

        如果程序启动时已经超过 runtime，则立即继续执行。
        """

        last_whole_log = 0.0

        while True:
            self.check_stop()
            now_time = datetime.datetime.now()
            remaining = (self.runtime - now_time).total_seconds()

            if remaining <= 0:
                self.log(f"已到达启动时间，当前时间：{datetime.datetime.now():%Y-%m-%d %H:%M:%S.%f}")
                return

            # 只在距离较远时降低日志频率，避免刷屏。
            if remaining > 15:
                now = time.time()
                if now - last_whole_log >= 15:
                    self.log(f"距离启动还有 {remaining:.1f} 秒，继续等待。")
                    last_whole_log = now

                # 避免一次 sleep 跨过最后 15 秒高精度区。
                time.sleep(min(15, max(0.1, remaining - 15)))

            elif remaining > 1:
                time.sleep(0.1)
            else:
                time.sleep(0.01)

    def _safe_get_json(self, url: str):
        self.check_stop()

        try:
            response = self.session_requests.get(
                url,
                timeout=self.request_timeout,
            )
        except RequestException as e:
            raise RuntimeError(f"GET 请求失败：{e}") from e

        try:
            return response.json()
        except ValueError as e:
            text_preview = response.text[:300]
            raise RuntimeError(
                f"GET 返回内容不是合法 JSON，状态码：{response.status_code}，"
                f"返回前 300 字符：{text_preview}"
            ) from e
        finally:
            response.close()

    def _safe_post_json(self, url: str, data: str):
        self.check_stop()

        try:
            response = self.session_requests.post(
                url,
                data=data,
                headers=self.headers,
                timeout=self.request_timeout,
            )
        except RequestException as e:
            raise RuntimeError(f"POST 请求失败：{e}") from e

        try:
            return response.json()
        except ValueError as e:
            text_preview = response.text[:300]
            raise RuntimeError(
                f"POST 返回内容不是合法 JSON，状态码：{response.status_code}，"
                f"返回前 300 字符：{text_preview}"
            ) from e
        finally:
            response.close()

    def check_wxkey(self):
        resp = self._safe_get_json(self.getform_url)

        if not isinstance(resp, list) or len(resp) < 2:
            raise RuntimeError(f"接口返回结构异常，可能 wxkey 已失效：{resp}")

        if not resp[0]:
            raise RuntimeError(f"接口返回失败，可能 wxkey 已失效：{resp}")

        return True

    def get_idle_ground(self):
        resp = self._safe_get_json(self.getform_url)

        if not isinstance(resp, list) or len(resp) < 2:
            raise RuntimeError(f"获取场地失败，返回结构异常：{resp}")

        if not resp[0]:
            raise RuntimeError(f"获取场地失败，wxkey 可能失效：{resp}")

        try:
            rows = json.loads(resp[1])["rows"]
        except Exception as e:
            raise RuntimeError(f"解析场地信息失败，原始返回：{resp}") from e

        valid_dict = defaultdict(list)

        for item in rows:
            if "timemc" not in item or "endtimemc" not in item:
                continue

            time_span = f"{item['timemc']}-{item['endtimemc']}"

            for key, value in item.items():
                if key.startswith("c") and value == "i":
                    valid_dict[time_span].append(key)

        return dict(valid_dict)

    def wait_until_available(self):
        """
        到点之后轮询获取可预约场地。

        关键逻辑：
        - GET 超时不会导致整个任务结束。
        - 所有异常都会记录并继续重试。
        - 直到超过 max_wait_available_seconds 才最终失败。
        """

        start_time = time.time()
        last_error = None
        attempt = 0

        while True:
            self.check_stop()
            attempt += 1

            try:
                valid_dict = self.get_idle_ground()

                if valid_dict:
                    self.log(f"第 {attempt} 次获取到可预约场地。")
                    return valid_dict

                if attempt == 1 or attempt % 10 == 0:
                    self.log(f"第 {attempt} 次查询：暂无可预约场地。")

            except Exception as e:
                last_error = e
                self.log(f"第 {attempt} 次查询失败：{e}")

            elapsed = time.time() - start_time

            if elapsed >= self.max_wait_available_seconds:
                if last_error:
                    raise TimeoutError(
                        f"超过 {self.max_wait_available_seconds} 秒仍未获取到可预约场地。"
                        f"最后一次错误：{last_error}"
                    )
                raise TimeoutError(
                    f"超过 {self.max_wait_available_seconds} 秒仍未获取到可预约场地。"
                )

            time.sleep(self.poll_interval)

    def sort_priority(self, valid_dict: dict):
        sorted_dict = {}

        for time_span, available_places in valid_dict.items():
            sorted_places = [
                place_num
                for place_num in self.priority
                if f"c{place_num}" in available_places
            ]
            sorted_dict[time_span] = sorted_places

        return sorted_dict

    def create_cdstring(self, valid_dict: dict):
        sorted_valid_dict = self.sort_priority(valid_dict)

        cdstrings = {}
        sub_template = "{}:{},{};"

        for time_span, places in sorted_valid_dict.items():
            need_count = int(self.order[time_span])

            if need_count <= 0:
                continue

            if not places:
                continue

            candidates = [
                sub_template.format(self.hall, place_num, time_span)
                for place_num in places
            ]

            cdstrings[time_span] = {
                "need_count": need_count,
                "candidates": candidates,
            }

        return cdstrings

    def post_order(self, cdstring: dict):
        result = {}

        for reserve_time, reserve_info in cdstring.items():
            self.check_stop()

            need_count = reserve_info["need_count"]
            candidates = reserve_info["candidates"]

            result[reserve_time] = {
                "need_count": need_count,
                "success": [],
                "failed": [],
            }

            self.log(f"\n开始预约时间段：{reserve_time}，目标数量：{need_count}")

            for place in candidates:
                self.check_stop()

                if len(result[reserve_time]["success"]) >= need_count:
                    break

                start_t = time.time()

                searchparam = quote(
                    f'{{"datestring":"{self.orderdate}",'
                    f'"cdstring":"{place}",'
                    f'"paytype":"M"}}'
                )

                data = (
                    f"searchparam={searchparam}"
                    f"&wxkey={self.wxkey}"
                    f"&classname=saasbllclass.CommonFuntion"
                    f"&funname=MemberOrderfromWx"
                )

                self.log(f"正在尝试预约：{place}")

                try:
                    resp_json = self._safe_post_json(
                        self.submit_url,
                        data=data,
                    )
                except Exception as e:
                    self.log(f"预约请求异常：{e}")
                    result[reserve_time]["failed"].append(
                        {
                            "place": place,
                            "reason": str(e),
                        }
                    )
                    continue

                self.log(f"服务器返回：{resp_json}")
                self.log(f"本次预约耗时：{time.time() - start_t:.3f} s")

                if not isinstance(resp_json, list) or len(resp_json) == 0:
                    result[reserve_time]["failed"].append(
                        {
                            "place": place,
                            "reason": f"返回结构异常：{resp_json}",
                        }
                    )
                    continue

                success = bool(resp_json[0])

                if success:
                    result[reserve_time]["success"].append(
                        {
                            "place": place,
                            "response": resp_json,
                        }
                    )
                    self.log(f"预约成功：{place}")
                else:
                    result[reserve_time]["failed"].append(
                        {
                            "place": place,
                            "response": resp_json,
                        }
                    )
                    self.log(f"预约失败：{place}")

            success_count = len(result[reserve_time]["success"])

            if success_count == 0:
                self.log(f"时间段 {reserve_time} 没有预约成功。")
            elif success_count < need_count:
                self.log(f"时间段 {reserve_time} 部分成功：{success_count}/{need_count}")
            else:
                self.log(f"时间段 {reserve_time} 达到目标数量：{success_count}/{need_count}")

        return result

    def run(self):
        self.waiting_runtime()

        self.log(f"Start the code, time is: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
        start = time.time()

        self.log("正式预约流程开始。")
        self.log("提示：wxkey 建议提前通过页面里的“检查 wxkey”按钮验证；正式启动时不再单独阻塞检查。")
        self.log("开始轮询可预约场地；若 GET 超时，会继续重试，直到超过“最多等待”时间。")

        valid_dict = self.wait_until_available()

        self.log(f"Get available places, time is: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
        self.log("可预约场地：")
        self.log(pformat(valid_dict))

        cdstring = self.create_cdstring(valid_dict)

        self.log("\n按照优先级生成的预约候选：")
        self.log(pformat(cdstring))

        self.log(f"Time spent before ordering: {time.time() - start:.3f} s")

        if not cdstring:
            self.log("没有符合当前配置的可预约场地，程序结束。")
            return {}

        reserve_result = self.post_order(cdstring)

        self.log("\nReserve information:")
        self.log(pformat(reserve_result))
        self.log(f"Total time spent: {time.time() - start:.3f} s")

        return reserve_result


def make_json_safe(value: Any):
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dict):
        return {str(k): make_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [make_json_safe(item) for item in value]
    return value


@dataclass
class TaskState:
    id: str
    config: dict
    created_at: str
    status: str = "waiting"
    logs: list[str] = field(default_factory=list)
    result: Any = None
    error: str | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, message: str):
        line = f"[{datetime.datetime.now():%H:%M:%S}] {message}"
        with self.lock:
            self.logs.append(line)
        append_run_log(f"任务 {self.id} | {message}")

    def set_status(self, status: str):
        with self.lock:
            self.status = status

    def safe_view(self):
        config = self.config.copy()
        config.pop("wxkey", None)
        return {
            "id": self.id,
            "status": self.status,
            "created_at": self.created_at,
            "config": make_json_safe(config),
            "error": self.error,
            "result": make_json_safe(self.result),
            "log_count": len(self.logs),
        }


class TaskManager:
    def __init__(self):
        self.tasks: dict[str, TaskState] = {}
        self.lock = threading.Lock()

    def create_task(self, config: dict) -> TaskState:
        task_id = uuid.uuid4().hex[:10]
        task = TaskState(
            id=task_id,
            config=config,
            created_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

        thread = threading.Thread(
            target=self._run_task,
            args=(task,),
            daemon=True,
            name=f"reserve-task-{task_id}",
        )
        task.thread = thread

        with self.lock:
            self.tasks[task_id] = task

        thread.start()
        return task

    def _run_task(self, task: TaskState):
        task.set_status("running")
        task.log("任务线程已启动。")

        try:
            reserve = Reserve(
                require=task.config["require"],
                runtime=task.config["runtime"],
                wxkey=task.config["wxkey"],
                priority=task.config["priority"],
                request_timeout=task.config["request_timeout"],
                poll_interval=task.config["poll_interval"],
                max_wait_available_seconds=task.config["max_wait_available_seconds"],
                logger=task.log,
                stop_checker=task.stop_event.is_set,
            )
            result = reserve.run()
            task.result = result

            if task.stop_event.is_set():
                task.set_status("stopped")
                task.log("任务已停止。")
            else:
                task.set_status("finished")
                task.log("任务完成。")

        except StopRequested as e:
            task.error = str(e)
            task.set_status("stopped")
            task.log(str(e))
        except Exception as e:
            task.error = str(e)
            task.set_status("error")
            task.log(f"任务异常结束：{e}")

    def stop_task(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if not task:
            return False
        task.stop_event.set()
        task.log("已收到停止请求。")
        return True

    def remove_task(self, task_id: str) -> bool:
        with self.lock:
            return self.tasks.pop(task_id, None) is not None

    def get_task(self, task_id: str) -> TaskState | None:
        with self.lock:
            return self.tasks.get(task_id)

    def list_tasks(self) -> list[dict]:
        with self.lock:
            items = list(self.tasks.values())
        return [task.safe_view() for task in sorted(items, key=lambda x: x.created_at, reverse=True)]

    def list_task_logs(self) -> list[dict]:
        with self.lock:
            items = list(self.tasks.values())

        groups = []
        for task in sorted(items, key=lambda x: x.created_at, reverse=True):
            view = task.safe_view()
            with task.lock:
                logs = list(task.logs)
            view["logs"] = logs
            groups.append(view)
        return groups


task_manager = TaskManager()
app = Flask(__name__)


def parse_runtime(value: str) -> datetime.datetime:
    if not value:
        raise ValueError("请设置启动时间。")

    # 支持 HTML datetime-local，例如 2026-05-27T08:00
    try:
        return datetime.datetime.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"启动时间格式错误：{value}") from e


def collect_backend_config(payload: dict) -> dict:
    runtime = parse_runtime(payload.get("runtime", ""))

    hall = payload.get("hall", "A")
    if hall not in DEFAULT_PRIORITY:
        raise ValueError("场馆参数错误。")

    wxkey = normalize_wxkey(payload.get("wxkey", ""))
    if not wxkey:
        raise ValueError("请先输入 wxkey。")

    order = payload.get("order") or {}
    normalized_order = {slot: int(order.get(slot, 0) or 0) for slot in TIME_SLOTS}

    if all(value <= 0 for value in normalized_order.values()):
        raise ValueError("请至少选择一个时间段。")

    advanced = load_settings()["advanced"]
    hall_advanced = advanced["by_hall"].get(hall) or {}

    selected_places = payload.get("selected_places") or []
    if not selected_places:
        selected_places = hall_advanced.get("selected_places") or DEFAULT_PRIORITY[hall]
    selected_places = [int(x) for x in selected_places]

    if not selected_places:
        raise ValueError("请至少选择一个场地。")

    raw_priority = payload.get("priority") or []
    if not raw_priority:
        raw_priority = hall_advanced.get("priority") or selected_places
    priority = [int(x) for x in raw_priority if int(x) in selected_places]

    if not priority:
        raise ValueError("优先级里没有任何已勾选的场地。")

    for place in selected_places:
        if place not in priority:
            priority.append(place)

    request_timeout = float(payload.get("request_timeout", advanced["request_timeout"]))
    poll_interval_ms = float(payload.get("poll_interval_ms", advanced["poll_interval_ms"]))
    max_wait = float(payload.get("max_wait_available_seconds", advanced["max_wait_available_seconds"]))

    if request_timeout <= 0:
        raise ValueError("请求超时必须大于 0。")
    if poll_interval_ms < 50:
        raise ValueError("轮询间隔不建议低于 50 ms。")
    if max_wait <= 0:
        raise ValueError("最多等待必须大于 0。")

    return {
        "require": {
            "hall": hall,
            "order": normalized_order,
        },
        "runtime": runtime,
        "wxkey": wxkey,
        "priority": priority,
        "selected_places": selected_places,
        "request_timeout": request_timeout,
        "poll_interval": poll_interval_ms / 1000.0,
        "poll_interval_ms": poll_interval_ms,
        "max_wait_available_seconds": max_wait,
        "hall_name": HALL_NAMES.get(hall, hall),
        "orderdate": (runtime + datetime.timedelta(days=1)).strftime("%Y-%m-%d"),
    }


def split_config_by_time_slot(config: dict) -> list[dict]:
    selected_slots = [
        (slot, int(count))
        for slot, count in config["require"]["order"].items()
        if int(count) > 0
    ]

    if not selected_slots:
        raise ValueError("请至少选择一个时间段。")

    batch_id = uuid.uuid4().hex[:8]
    split_configs = []

    for slot, count in selected_slots:
        order = {time_slot: 0 for time_slot in TIME_SLOTS}
        order[slot] = count

        split_config = config.copy()
        split_config["require"] = {
            "hall": config["require"]["hall"],
            "order": order,
        }
        split_config["batch_id"] = batch_id
        split_config["time_slot"] = slot
        split_config["time_slot_count"] = count
        split_configs.append(split_config)

    return split_configs


@app.route("/")
def index():
    for ui_dir in (UI_DIST_DIR, SOURCE_UI_DIST_DIR):
        path = os.path.join(ui_dir, "index.html")
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            pass

    external_html = os.path.join(get_app_dir(), "reservation_ui.html")
    source_html = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reservation_ui.html")
    for path in (external_html, source_html):
        try:
            with open(path, "r", encoding="utf-8") as f:
                html = f.read()
            html = html.replace("PLACEHOLDER_TIME_SLOTS", json.dumps(TIME_SLOTS, ensure_ascii=False))
            html = html.replace("PLACEHOLDER_DEFAULT_PRIORITY", json.dumps(DEFAULT_PRIORITY, ensure_ascii=False))
            return html
        except OSError:
            pass
    return HTML_PAGE


@app.route("/assets/<path:filename>")
def ui_assets(filename: str):
    for ui_dir in (UI_DIST_DIR, SOURCE_UI_DIST_DIR):
        asset_dir = os.path.join(ui_dir, "assets")
        if os.path.exists(os.path.join(asset_dir, filename)):
            return send_from_directory(asset_dir, filename)
    return ("Not found", 404)


@app.route("/<path:filename>")
def ui_public_file(filename: str):
    allowed_extensions = {".mp4", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico"}
    _, extension = os.path.splitext(filename.lower())
    if extension not in allowed_extensions:
        return ("Not found", 404)

    for ui_dir in (UI_DIST_DIR, SOURCE_UI_DIST_DIR):
        file_path = os.path.join(ui_dir, filename)
        if os.path.isfile(file_path):
            return send_from_directory(ui_dir, filename)
    return ("Not found", 404)


@app.route("/api/defaults")
def defaults():
    now = datetime.datetime.now()
    default_runtime = datetime.datetime(now.year, now.month, now.day, 8, 0, 0)
    return jsonify({
        "time_slots": TIME_SLOTS,
        "halls": HALLS,
        "default_priority": DEFAULT_PRIORITY,
        "advanced_settings": load_settings()["advanced"],
        "settings_path": SETTINGS_PATH,
        "default_runtime": default_runtime.strftime("%Y-%m-%dT%H:%M"),
    })


@app.route("/api/advanced-settings")
def api_get_advanced_settings():
    return jsonify({
        "ok": True,
        "settings": load_settings()["advanced"],
        "settings_path": SETTINGS_PATH,
    })


@app.route("/api/advanced-settings", methods=["POST"])
def api_save_advanced_settings():
    try:
        payload = request.get_json(force=True)
        advanced = save_advanced_settings(payload.get("settings") or payload)
        return jsonify({
            "ok": True,
            "settings": advanced,
            "settings_path": SETTINGS_PATH,
            "message": "高级参数设置已保存。",
        })
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 400


@app.route("/api/normalize-wxkey", methods=["POST"])
def api_normalize_wxkey():
    payload = request.get_json(force=True)
    return jsonify({"wxkey": normalize_wxkey(payload.get("text", ""))})


@app.route("/api/check-wxkey", methods=["POST"])
def api_check_wxkey():
    try:
        payload = request.get_json(force=True)
        config = collect_backend_config(payload)
        check_timeout = max(float(config["request_timeout"]), 10.0)
        reserve = Reserve(
            require=config["require"],
            runtime=config["runtime"],
            wxkey=config["wxkey"],
            priority=config["priority"],
            request_timeout=check_timeout,
            poll_interval=config["poll_interval"],
            max_wait_available_seconds=config["max_wait_available_seconds"],
        )
        reserve.check_wxkey()
        return jsonify({"ok": True, "message": "wxkey 检查通过。"})
    except Timeout:
        return jsonify({
            "ok": False,
            "message": "检查 wxkey 请求超时。当前网络或预约服务器响应较慢，不一定代表密钥失效；请稍后重试。",
        }), 408
    except Exception as e:
        if "Read timed out" in str(e) or "timed out" in str(e):
            return jsonify({
                "ok": False,
                "message": "检查 wxkey 请求超时。当前网络或预约服务器响应较慢，不一定代表密钥失效；请稍后重试。",
            }), 408
        return jsonify({"ok": False, "message": str(e)}), 400


@app.route("/api/tasks", methods=["POST"])
def api_create_task():
    try:
        payload = request.get_json(force=True)
        config = collect_backend_config(payload)
        split_configs = split_config_by_time_slot(config)
        tasks = [task_manager.create_task(item) for item in split_configs]
        task_views = [task.safe_view() for task in tasks]
        return jsonify({
            "ok": True,
            "batch": len(task_views) > 1,
            "batch_id": split_configs[0]["batch_id"],
            "task": task_views[0],
            "tasks": task_views,
            "message": f"已按时间段拆分创建 {len(task_views)} 个任务线程。",
        })
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 400


@app.route("/api/tasks")
def api_list_tasks():
    return jsonify({"tasks": task_manager.list_tasks()})


@app.route("/api/tasks/<task_id>")
def api_get_task(task_id):
    task = task_manager.get_task(task_id)
    if not task:
        return jsonify({"ok": False, "message": "任务不存在。"}), 404
    return jsonify({"ok": True, "task": task.safe_view()})


@app.route("/api/tasks/<task_id>/logs")
def api_task_logs(task_id):
    task = task_manager.get_task(task_id)
    if not task:
        return jsonify({"ok": False, "message": "任务不存在。"}), 404

    cursor = int(request.args.get("cursor", 0))
    with task.lock:
        logs = task.logs[cursor:]
        next_cursor = len(task.logs)
        status = task.status
        error = task.error
        result = task.result

    return jsonify({
        "ok": True,
        "logs": logs,
        "next_cursor": next_cursor,
        "status": status,
        "error": error,
        "result": result,
    })


@app.route("/api/tasks/<task_id>/stop", methods=["POST"])
def api_stop_task(task_id):
    ok = task_manager.stop_task(task_id)
    if not ok:
        return jsonify({"ok": False, "message": "任务不存在。"}), 404
    return jsonify({"ok": True, "message": "已请求停止任务。"})


HTML_PAGE = r"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>场地自动预约控制台 Web 版</title>
  <style>
    :root {
      --text: rgba(15, 23, 42, .92);
      --muted: rgba(71, 85, 105, .78);
      --glass: rgba(255, 255, 255, .56);
      --glass-strong: rgba(255, 255, 255, .72);
      --border: rgba(255, 255, 255, .72);
      --primary: rgba(79, 70, 229, .92);
      --danger: rgba(244, 63, 94, .9);
      --success: rgba(16, 185, 129, .9);
      --shadow: 0 24px 80px rgba(31, 41, 55, .16);
      --radius: 28px;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      min-height: 100vh;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", "Microsoft YaHei", sans-serif;
      color: var(--text);
      background:
        radial-gradient(circle at 15% 12%, rgba(96, 165, 250, .35), transparent 28%),
        radial-gradient(circle at 85% 20%, rgba(216, 180, 254, .42), transparent 30%),
        radial-gradient(circle at 70% 86%, rgba(167, 243, 208, .42), transparent 32%),
        linear-gradient(135deg, #dce9ff 0%, #f5e6ff 42%, #fff8f0 74%, #e8fff5 100%);
      background-attachment: fixed;
    }

    .page {
      max-width: 1400px;
      margin: 0 auto;
      padding: 28px;
    }

    .topbar, .card {
      background: var(--glass);
      border: 1px solid var(--border);
      box-shadow: var(--shadow);
      backdrop-filter: blur(22px) saturate(180%);
      -webkit-backdrop-filter: blur(22px) saturate(180%);
      border-radius: var(--radius);
    }

    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 22px 24px;
      margin-bottom: 20px;
    }

    h1 {
      margin: 0;
      font-size: 32px;
      letter-spacing: -0.8px;
    }

    .subtitle {
      margin-top: 6px;
      color: var(--muted);
      font-size: 14px;
    }

    .pill {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 98px;
      padding: 8px 14px;
      border-radius: 999px;
      background: rgba(255, 255, 255, .62);
      border: 1px solid rgba(255, 255, 255, .85);
      color: var(--muted);
      font-weight: 700;
    }

    .grid {
      display: grid;
      grid-template-columns: minmax(480px, 1.1fr) minmax(440px, .9fr);
      gap: 20px;
    }

    .stack {
      display: flex;
      flex-direction: column;
      gap: 20px;
    }

    .card {
      padding: 20px;
    }

    .card h2 {
      margin: 0 0 14px;
      font-size: 18px;
      letter-spacing: -.2px;
    }

    .hint {
      color: var(--muted);
      font-size: 13px;
      line-height: 1.55;
      margin-bottom: 14px;
    }

    label {
      display: block;
      font-size: 13px;
      font-weight: 700;
      color: rgba(30, 41, 59, .82);
      margin-bottom: 8px;
    }

    input, select {
      width: 100%;
      border: 1px solid rgba(255, 255, 255, .9);
      background: rgba(255, 255, 255, .64);
      color: var(--text);
      border-radius: 16px;
      padding: 12px 14px;
      outline: none;
      font-size: 14px;
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, .75);
    }

    input:focus, select:focus {
      border-color: rgba(99, 102, 241, .7);
      background: rgba(255, 255, 255, .82);
    }

    .form-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
    }

    .span-2 { grid-column: span 2; }

    .time-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      max-height: 290px;
      overflow: auto;
      padding-right: 6px;
    }

    .time-row, .place-row {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 10px 11px;
      border-radius: 18px;
      background: rgba(255, 255, 255, .4);
      border: 1px solid rgba(255, 255, 255, .68);
    }

    .time-row input[type="checkbox"], .place-row input[type="checkbox"] {
      width: 18px;
      height: 18px;
      accent-color: rgb(79, 70, 229);
    }

    .time-row .slot {
      flex: 1;
      font-weight: 700;
      font-size: 13px;
    }

    .time-row input[type="number"] {
      width: 78px;
      padding: 8px 10px;
    }

    .place-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 10px;
    }

    .actions {
      display: flex;
      gap: 12px;
      flex-wrap: wrap;
    }

    button {
      border: none;
      cursor: pointer;
      border-radius: 17px;
      padding: 12px 18px;
      font-weight: 800;
      font-size: 14px;
      color: rgba(15, 23, 42, .9);
      background: rgba(255, 255, 255, .7);
      transition: transform .15s ease, background .15s ease, box-shadow .15s ease;
    }

    button:hover {
      transform: translateY(-1px);
      background: rgba(255, 255, 255, .88);
      box-shadow: 0 10px 30px rgba(31, 41, 55, .12);
    }

    button.primary { background: var(--primary); color: white; }
    button.danger { background: var(--danger); color: white; }
    button.success { background: var(--success); color: white; }

    .task-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
      max-height: 240px;
      overflow: auto;
      padding-right: 4px;
    }

    .task-item {
      padding: 12px;
      border-radius: 18px;
      background: rgba(255, 255, 255, .45);
      border: 1px solid rgba(255, 255, 255, .68);
      cursor: pointer;
    }

    .task-item.active {
      outline: 2px solid rgba(99, 102, 241, .55);
      background: rgba(255, 255, 255, .65);
    }

    .task-title {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      font-weight: 800;
      font-size: 13px;
      margin-bottom: 6px;
    }

    .task-meta {
      color: var(--muted);
      font-size: 12px;
      line-height: 1.5;
    }

    .status {
      padding: 4px 9px;
      border-radius: 999px;
      background: rgba(255, 255, 255, .75);
      font-size: 12px;
      white-space: nowrap;
    }

    .status.running { background: rgba(59, 130, 246, .2); color: rgba(30, 64, 175, .95); }
    .status.finished { background: rgba(16, 185, 129, .2); color: rgba(6, 95, 70, .95); }
    .status.error { background: rgba(244, 63, 94, .2); color: rgba(159, 18, 57, .95); }
    .status.stopped { background: rgba(148, 163, 184, .2); color: rgba(51, 65, 85, .95); }

    .logbox {
      min-height: 340px;
      max-height: 520px;
      overflow: auto;
      white-space: pre-wrap;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
      font-size: 12px;
      line-height: 1.55;
      padding: 14px;
      border-radius: 20px;
      background: rgba(255, 255, 255, .52);
      border: 1px solid rgba(255, 255, 255, .72);
    }

    .toast {
      position: fixed;
      right: 24px;
      bottom: 24px;
      z-index: 20;
      max-width: 520px;
      padding: 14px 16px;
      border-radius: 18px;
      background: rgba(255, 255, 255, .86);
      border: 1px solid rgba(255, 255, 255, .95);
      box-shadow: 0 20px 60px rgba(31, 41, 55, .22);
      backdrop-filter: blur(18px) saturate(180%);
      color: var(--text);
      display: none;
    }

    .toast.show { display: block; }

    .modal-mask {
      position: fixed;
      inset: 0;
      display: none;
      align-items: center;
      justify-content: center;
      background: rgba(15, 23, 42, .24);
      backdrop-filter: blur(12px);
      z-index: 30;
      padding: 22px;
    }

    .modal-mask.show { display: flex; }

    .modal {
      width: min(680px, 100%);
      padding: 22px;
      border-radius: 28px;
      background: rgba(248, 250, 252, .94);
      border: 1px solid rgba(255, 255, 255, .95);
      box-shadow: 0 26px 90px rgba(15, 23, 42, .25);
    }

    .modal h3 {
      margin: 0 0 12px;
      font-size: 20px;
    }

    .modal pre {
      margin: 0;
      white-space: pre-wrap;
      background: rgba(255, 255, 255, .7);
      border: 1px solid rgba(226, 232, 240, .9);
      padding: 14px;
      border-radius: 16px;
      line-height: 1.5;
      max-height: 360px;
      overflow: auto;
    }

    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      margin-top: 16px;
    }

    @media (max-width: 980px) {
      .grid { grid-template-columns: 1fr; }
      .form-grid { grid-template-columns: 1fr; }
      .span-2 { grid-column: span 1; }
      .time-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div class="page">
    <header class="topbar">
      <div>
        <h1>神秘小软件 Web 版</h1>
        <div class="subtitle">本地运行 · 浏览器控制 · 多任务预约 · 苹果磨砂玻璃风格</div>
      </div>
      <div class="pill" id="serverStatus">本地服务</div>
    </header>

    <main class="grid">
      <section class="stack">
        <div class="card">
          <h2>启动设置</h2>
          <div class="form-grid">
            <div>
              <label>启动时间</label>
              <input id="runtime" type="datetime-local" />
            </div>
            <div>
              <label>选择场馆</label>
              <select id="hall">
                <option value="A">副馆 A</option>
                <option value="Y">主馆 Y</option>
                <option value="G">古镇口 G</option>
              </select>
            </div>
            <div class="span-2">
              <label>wxkey 明文或完整链接</label>
              <input id="wxkey" type="text" placeholder="可以直接粘贴完整链接，程序会自动提取 wxkey=...& 中间部分" />
            </div>
            <div class="span-2 hint" id="orderdateHint">预约日期：-</div>
          </div>
        </div>

        <div class="card">
          <h2>时间段与数量</h2>
          <div class="hint">勾选要预约的时间段；数量表示该时间段最多预约几个场地。</div>
          <div class="time-grid" id="timeGrid"></div>
        </div>

        <div class="card">
          <h2>操作</h2>
          <div class="actions">
            <button id="checkBtn">检查 wxkey</button>
            <button id="startBtn" class="primary">启动新任务</button>
            <button id="refreshBtn">刷新任务列表</button>
            <button id="stopBtn" class="danger">停止当前任务</button>
          </div>
        </div>
      </section>

      <section class="stack">
        <div class="card">
          <h2>任务列表</h2>
          <div class="task-list" id="taskList"></div>
        </div>

        <div class="card">
          <h2>当前任务日志</h2>
          <div class="logbox" id="logBox">还没有选择任务。</div>
        </div>
      </section>
    </main>
  </div>

  <div class="toast" id="toast"></div>

  <div class="modal-mask" id="confirmModal">
    <div class="modal">
      <h3>确认启动任务</h3>
      <pre id="confirmText"></pre>
      <div class="modal-actions">
        <button id="cancelConfirm">取消</button>
        <button id="confirmStart" class="primary">确认启动</button>
      </div>
    </div>
  </div>

  <script>
    const TIME_SLOTS = PLACEHOLDER_TIME_SLOTS;
    const DEFAULT_PRIORITY = PLACEHOLDER_DEFAULT_PRIORITY;

    const hallEl = document.getElementById("hall");
    const runtimeEl = document.getElementById("runtime");
    const wxkeyEl = document.getElementById("wxkey");
    const orderdateHintEl = document.getElementById("orderdateHint");
    const timeGridEl = document.getElementById("timeGrid");
    const taskListEl = document.getElementById("taskList");
    const logBoxEl = document.getElementById("logBox");
    const toastEl = document.getElementById("toast");
    const confirmModalEl = document.getElementById("confirmModal");
    const confirmTextEl = document.getElementById("confirmText");

    let selectedTaskId = null;
    let logCursor = 0;
    let pendingPayload = null;
    let advancedSettings = null;

    function showToast(text) {
      toastEl.textContent = text;
      toastEl.classList.add("show");
      setTimeout(() => toastEl.classList.remove("show"), 3600);
    }

    function defaultRuntimeString() {
      const now = new Date();
      const y = now.getFullYear();
      const m = String(now.getMonth() + 1).padStart(2, "0");
      const d = String(now.getDate()).padStart(2, "0");
      return `${y}-${m}-${d}T08:00`;
    }

    function updateOrderdateHint() {
      const value = runtimeEl.value;
      if (!value) {
        orderdateHintEl.textContent = "预约日期：-";
        return;
      }
      const dt = new Date(value);
      dt.setDate(dt.getDate() + 1);
      const y = dt.getFullYear();
      const m = String(dt.getMonth() + 1).padStart(2, "0");
      const d = String(dt.getDate()).padStart(2, "0");
      orderdateHintEl.textContent = `预约日期：${y}-${m}-${d}，也就是启动时间的第二天`;
    }

    function buildTimeGrid() {
      timeGridEl.innerHTML = "";
      for (const slot of TIME_SLOTS) {
        const row = document.createElement("div");
        row.className = "time-row";

        const checked = ["16:00-17:00", "17:00-18:00", "18:00-19:00", "19:00-20:00", "20:00-21:00"].includes(slot);

        row.innerHTML = `
          <input type="checkbox" class="time-check" data-slot="${slot}" ${checked ? "checked" : ""}>
          <div class="slot">${slot}</div>
          <input type="number" class="time-count" data-slot="${slot}" min="0" max="8" value="${checked ? 1 : 0}">
        `;

        const cb = row.querySelector(".time-check");
        const num = row.querySelector(".time-count");

        cb.addEventListener("change", () => {
          if (cb.checked && Number(num.value) <= 0) num.value = 1;
          if (!cb.checked) num.value = 0;
        });

        num.addEventListener("input", () => {
          cb.checked = Number(num.value) > 0;
        });

        timeGridEl.appendChild(row);
      }
    }

    function normalizeWxkeyLocal(text) {
      text = (text || "").trim();
      if (!text.includes("wxkey=")) return text;
      try {
        const url = new URL(text);
        const value = url.searchParams.get("wxkey");
        if (value) return value.trim();
      } catch (e) {}
      return text.split("wxkey=", 2)[1].split("&", 1)[0].trim();
    }

    function normalizeWxkeyField() {
      const fixed = normalizeWxkeyLocal(wxkeyEl.value);
      if (fixed !== wxkeyEl.value.trim()) {
        wxkeyEl.value = fixed;
        showToast("已自动从完整链接中提取 wxkey。");
      }
      return fixed;
    }

    function fallbackAdvancedSettings() {
      return {
        by_hall: Object.fromEntries(
          Object.entries(DEFAULT_PRIORITY).map(([hall, places]) => [
            hall,
            {
              selected_places: [...places],
              priority: [...places],
            },
          ])
        ),
        request_timeout: 3,
        poll_interval_ms: 100,
        max_wait_available_seconds: 30,
      };
    }

    async function loadAdvancedSettings() {
      try {
        const res = await fetch("/api/advanced-settings");
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.message || "读取高级参数失败");
        advancedSettings = data.settings;
      } catch (e) {
        advancedSettings = fallbackAdvancedSettings();
        showToast("高级参数读取失败，已临时使用默认值。");
      }
      return advancedSettings;
    }

    async function getAdvancedSettings() {
      return await loadAdvancedSettings();
    }

    async function collectPayload() {
      const wxkey = normalizeWxkeyField();
      if (!wxkey) throw new Error("请先输入 wxkey。");

      const order = {};
      document.querySelectorAll(".time-count").forEach(input => {
        const slot = input.dataset.slot;
        const value = Number(input.value || 0);
        order[slot] = value > 0 ? value : 0;
      });

      if (Object.values(order).every(v => v <= 0)) {
        throw new Error("请至少选择一个时间段。");
      }

      const settings = await getAdvancedSettings();
      const hallSettings = settings.by_hall?.[hallEl.value] || {};
      const selectedPlaces = (hallSettings.selected_places || DEFAULT_PRIORITY[hallEl.value] || [])
        .map(Number)
        .filter(x => Number.isInteger(x) && x >= 1 && x <= 8);

      if (selectedPlaces.length === 0) {
        throw new Error("高级参数设置里没有为当前场馆选择任何场地。");
      }

      let priority = (hallSettings.priority || selectedPlaces)
        .map(Number)
        .filter(x => Number.isInteger(x) && selectedPlaces.includes(x));

      if (priority.length === 0) {
        throw new Error("高级参数设置里的优先级没有任何已勾选的场地。");
      }

      for (const p of selectedPlaces) {
        if (!priority.includes(p)) priority.push(p);
      }

      return {
        runtime: runtimeEl.value,
        hall: hallEl.value,
        wxkey,
        order,
        selected_places: selectedPlaces,
        priority,
        request_timeout: Number(settings.request_timeout || 3),
        poll_interval_ms: Number(settings.poll_interval_ms || 100),
        max_wait_available_seconds: Number(settings.max_wait_available_seconds || 30),
      };
    }

    function selectedTimesText(order) {
      return Object.entries(order)
        .filter(([_, v]) => Number(v) > 0)
        .map(([slot, count]) => `- ${slot}：${count} 个`)
        .join("\n");
    }

    function openConfirm(payload) {
      const runtime = payload.runtime.replace("T", " ");
      const dt = new Date(payload.runtime);
      dt.setDate(dt.getDate() + 1);
      const orderdate = `${dt.getFullYear()}-${String(dt.getMonth()+1).padStart(2,"0")}-${String(dt.getDate()).padStart(2,"0")}`;
      const hallName = hallEl.options[hallEl.selectedIndex].text;

      confirmTextEl.textContent =
`启动时间：${runtime}
预约日期：${orderdate}
场馆：${hallName}

时间段：
${selectedTimesText(payload.order)}

场地优先级：${payload.priority.join(",")}
请求超时：${payload.request_timeout} 秒
轮询间隔：${payload.poll_interval_ms} ms
最多等待：${payload.max_wait_available_seconds} 秒

注意：正式启动时不会再次强制检查 wxkey，建议提前点一次“检查 wxkey”。`;

      pendingPayload = payload;
      confirmModalEl.classList.add("show");
    }

    function closeConfirm() {
      confirmModalEl.classList.remove("show");
      pendingPayload = null;
    }

    async function checkWxkey() {
      try {
        const payload = await collectPayload();
        showToast("正在检查 wxkey...");
        const res = await fetch("/api/check-wxkey", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.message || "检查失败");
        showToast(data.message);
      } catch (err) {
        showToast(err.message);
      }
    }

    async function createTask(payload) {
      const res = await fetch("/api/tasks", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.message || "创建任务失败");

      selectedTaskId = data.task.id;
      logCursor = 0;
      logBoxEl.textContent = "";
      await refreshTasks();
      showToast(`任务已创建：${data.task.id}`);
    }

    async function refreshTasks() {
      const res = await fetch("/api/tasks");
      const data = await res.json();
      const tasks = data.tasks || [];

      taskListEl.innerHTML = "";
      if (tasks.length === 0) {
        taskListEl.innerHTML = `<div class="hint">暂无任务。点击“启动新任务”创建。</div>`;
        return;
      }

      for (const task of tasks) {
        const item = document.createElement("div");
        item.className = "task-item" + (task.id === selectedTaskId ? " active" : "");

        const cfg = task.config;
        const order = cfg.require?.order || {};
        const selected = Object.entries(order).filter(([_, v]) => Number(v) > 0);
        const timeText = selected.slice(0, 3).map(([k, v]) => `${k}×${v}`).join("，") + (selected.length > 3 ? "..." : "");

        item.innerHTML = `
          <div class="task-title">
            <span>${task.id}</span>
            <span class="status ${task.status}">${task.status}</span>
          </div>
          <div class="task-meta">
            ${task.created_at}<br>
            ${cfg.hall_name || cfg.require?.hall || ""} · ${cfg.orderdate || ""}<br>
            ${timeText || "无时间段"}
          </div>
        `;

        item.addEventListener("click", () => {
          selectedTaskId = task.id;
          logCursor = 0;
          logBoxEl.textContent = "";
          refreshTasks();
          pollLogs();
        });

        taskListEl.appendChild(item);
      }
    }

    async function pollLogs() {
      if (!selectedTaskId) return;
      try {
        const res = await fetch(`/api/tasks/${selectedTaskId}/logs?cursor=${logCursor}`);
        const data = await res.json();
        if (!res.ok || !data.ok) return;

        if (data.logs.length) {
          const prefix = logBoxEl.textContent && logBoxEl.textContent !== "还没有选择任务。" ? "\n" : "";
          logBoxEl.textContent += prefix + data.logs.join("\n");
          logBoxEl.scrollTop = logBoxEl.scrollHeight;
        }
        logCursor = data.next_cursor;
        await refreshTasks();
      } catch (e) {
        // 本地服务短暂不可达时不刷屏。
      }
    }

    async function stopCurrentTask() {
      if (!selectedTaskId) {
        showToast("请先选择一个任务。");
        return;
      }
      const res = await fetch(`/api/tasks/${selectedTaskId}/stop`, {method: "POST"});
      const data = await res.json();
      if (!res.ok || !data.ok) {
        showToast(data.message || "停止失败");
      } else {
        showToast(data.message);
        await pollLogs();
      }
    }

    document.getElementById("checkBtn").addEventListener("click", checkWxkey);
    document.getElementById("refreshBtn").addEventListener("click", refreshTasks);
    document.getElementById("stopBtn").addEventListener("click", stopCurrentTask);

    document.getElementById("startBtn").addEventListener("click", async () => {
      try {
        const payload = await collectPayload();
        openConfirm(payload);
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById("cancelConfirm").addEventListener("click", closeConfirm);
    document.getElementById("confirmStart").addEventListener("click", async () => {
      if (!pendingPayload) return;
      try {
        const payload = pendingPayload;
        closeConfirm();
        await createTask(payload);
      } catch (err) {
        showToast(err.message);
      }
    });

    wxkeyEl.addEventListener("blur", normalizeWxkeyField);
    runtimeEl.addEventListener("change", updateOrderdateHint);

    runtimeEl.value = defaultRuntimeString();
    buildTimeGrid();
    loadAdvancedSettings();
    updateOrderdateHint();
    refreshTasks();
    setInterval(pollLogs, 1000);
  </script>
</body>
</html>
"""

HTML_PAGE = HTML_PAGE.replace("PLACEHOLDER_TIME_SLOTS", json.dumps(TIME_SLOTS, ensure_ascii=False))
HTML_PAGE = HTML_PAGE.replace("PLACEHOLDER_DEFAULT_PRIORITY", json.dumps(DEFAULT_PRIORITY, ensure_ascii=False))


def main():
    print("本地 Web 版场地自动预约控制台已启动。")
    print("请在浏览器打开：http://127.0.0.1:5000")
    print("停止服务：在命令行窗口按 Ctrl+C")
    append_run_log("本地 Web 版场地自动预约控制台已启动。")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
