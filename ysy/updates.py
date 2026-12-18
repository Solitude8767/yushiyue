"""私有发行版的主动检查。仅使用已有 gh 登录，不读取令牌，也不自动执行下载内容。"""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from . import VERSION
from .model import Problem, check

REPO = "Solitude8767/yushiyue"
RELEASE_PAGE = f"https://github.com/{REPO}/releases"


STAGING = threading.Lock()


def cli():
    tool = shutil.which("gh.exe" if sys.platform == "win32" else "gh")
    check(tool, "未找到 GitHub CLI。请登录 GitHub，在项目仓库的 Releases 中手动检查。", 422)
    return tool


def latest():
    tool = cli()
    try:
        result = subprocess.run(
            [tool, "api", "--hostname", "github.com", f"repos/{REPO}/releases/latest"],
            timeout=15,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=True,
        )
        data = json.loads(result.stdout)
        tag = data["tag_name"]
        if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
            raise ValueError
        newer = tuple(map(int, tag[1:].split("."))) > tuple(map(int, VERSION.split(".")))
        info = {"tag": tag, "newer": newer, "page": RELEASE_PAGE + "/tag/" + tag, "asset": None}
        for item in data.get("assets", []):
            if (
                item.get("name") == f"YuShiYue-{tag}-Windows-x64.zip"
                and type(item.get("id")) is int
                and type(item.get("size")) is int
                and 0 < item["size"] < 200 * 1024 * 1024
                and re.fullmatch("sha256:[a-f0-9]{64}", item.get("digest") or "")
            ):
                info["asset"] = {k: item[k] for k in ("name", "id", "size", "digest")}
        return info
    except KeyError, TypeError, ValueError, subprocess.SubprocessError, OSError:
        raise Problem(
            "无法读取项目发行版。请确认 GitHub CLI 登录和仓库权限，或手动打开 Releases。", 422
        ) from None


def stage(root, tag):
    """仅保存更新包；不解压、不执行、不覆盖正在使用的版本。"""
    check(STAGING.acquire(False), "已有下载在进行。", 409)
    try:
        info = latest()
        asset = info["asset"]
        check(
            info["newer"] and info["tag"] == tag and asset,
            "没有与所选版本匹配的更新包，请重新检查。",
            409,
        )
        dest = root / "updates"
        dest.mkdir(exist_ok=True)
        output = dest / asset["name"]

        def valid(path):
            if not path.is_file() or path.stat().st_size != asset["size"]:
                return False
            with path.open("rb") as f:
                return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest() == asset["digest"]

        if output.exists():
            check(valid(output), "同名文件已存在但校验不符，请人工检查 updates 目录。", 409)
        else:
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                download = Path(tmp) / "package.tmp"
                with download.open("xb") as f:
                    subprocess.run(
                        [
                            cli(),
                            "api",
                            "--hostname",
                            "github.com",
                            f"repos/{REPO}/releases/assets/{asset['id']}",
                            "-H",
                            "Accept: application/octet-stream",
                        ],
                        timeout=180,
                        stdout=f,
                        stderr=subprocess.PIPE,
                        check=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                check(valid(download), "更新包大小或 SHA-256 校验失败，未安装。", 422)
                download.rename(output)
        return {"path": str(output), "digest": asset["digest"]}
    except OSError, subprocess.SubprocessError:
        raise Problem("更新包未保存，请检查 GitHub 登录、网络与磁盘空间。", 422) from None
    finally:
        STAGING.release()
