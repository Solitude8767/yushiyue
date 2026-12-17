"""私有发行版的主动检查。仅使用已有 gh 登录，不读取令牌，也不自动执行下载内容。"""

import json
import re
import shutil
import subprocess
import sys

from . import VERSION
from .model import Problem, check

REPO = "Solitude8767/yushiyue"
RELEASE_PAGE = f"https://github.com/{REPO}/releases"


def latest():
    tool = shutil.which("gh.exe" if sys.platform == "win32" else "gh")
    check(tool, "未找到 GitHub CLI。请登录 GitHub，在私密仓库的 Releases 中手动检查。", 422)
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
        return {"tag": tag, "newer": newer, "page": RELEASE_PAGE + "/tag/" + tag}
    except KeyError, TypeError, ValueError, subprocess.SubprocessError, OSError:
        raise Problem(
            "无法读取私密发行版。请确认 GitHub CLI 登录和仓库权限，或手动打开 Releases。", 422
        ) from None
