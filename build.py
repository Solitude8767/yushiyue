"""只从当前源码构建一个无授权组件的 Windows 客户端。中间物均置于临时区。"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ysy import APP_NAME, VERSION

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "ysy" / "web"
NAME = APP_NAME


def metadata():
    number = tuple(int(i) for i in VERSION.split(".")) + (0,)
    return f"""VSVersionInfo(
 ffi=FixedFileInfo(filevers={number!r},prodvers={number!r},mask=0x3f,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),
 kids=[StringFileInfo([StringTable('080404B0',[
 StringStruct('FileDescription','{NAME} · 场地预约助手'),
 StringStruct('FileVersion','{VERSION}'),
 StringStruct('ProductName','{NAME}'),
 StringStruct('ProductVersion','{VERSION}'),
 StringStruct('OriginalFilename','{NAME}.exe'),
 StringStruct('InternalName','YuShiYueHTTP')
 ])]),VarFileInfo([VarStruct('Translation',[2052,1200])])])"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "dist")
    p.add_argument("--window-test", action="store_true", help="同时测试隐藏的 WebView2 窗口")
    args = p.parse_args()
    if os.name != "nt":
        p.error("请在 Windows x64 上构建")
    if sys.maxsize < 2**32:
        p.error("请使用 64 位 Python")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    expected = {
        "index.html",
        "icons.js",
        "app.js",
        "intake.js",
        "style.css",
        "badminton_avatar.ico",
        "brand.mp4",
    }
    if set(f.name for f in WEB.iterdir()) != expected:
        raise RuntimeError("静态资源清单发生变化，请先检查发布边界。")
    with tempfile.TemporaryDirectory(prefix="yu-build-", ignore_cleanup_errors=True) as folder:
        tmp = Path(folder)
        info = tmp / "version.txt"
        info.write_text(metadata(), encoding="utf-8")
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--windowed",
            "--onefile",
            "--noupx",
            "--name",
            NAME,
            "--icon",
            str(WEB / "badminton_avatar.ico"),
            "--add-data",
            str(WEB) + ";ysy/web",
            "--version-file",
            str(info),
            "--distpath",
            str(tmp / "app"),
            "--specpath",
            str(tmp),
            "--workpath",
            str(tmp / "p"),
            "--exclude-module",
            "pytest",
            "--exclude-module",
            "tkinter",
            "--exclude-module",
            "cryptography",
            "--hidden-import",
            "pystray._win32",
            "--hidden-import",
            "webview.platforms.edgechromium",
            str(ROOT / "launcher.py"),
        ]
        subprocess.run(cmd, cwd=ROOT, check=True)
        exe = tmp / "app" / (NAME + ".exe")
        if not exe.is_file():
            raise RuntimeError("打包未生成本次程序。")
        for mode in ["self-test"] + (["window-test"] if args.window_test else []):
            result = tmp / (mode + ".json")
            subprocess.run([str(exe), "--" + mode, str(result)], timeout=100, check=True)
            data = json.loads(result.read_text("utf8"))
            print(data)
            if not data["ok"] or data["version"] != VERSION:
                raise RuntimeError("离线自检失败。")
        from PyInstaller.archive.readers import CArchiveReader

        archive = CArchiveReader(str(exe))
        pyz = next(n for n in archive.toc if n.lower().endswith(".pyz"))
        names = set(archive.toc) | set(archive.open_embedded_archive(pyz).toc)
        if not {"ysy.engine", "ysy.intake", "ysy.clipboard", "ysy.remembered"} <= names:
            raise RuntimeError("未找到完整预约引擎与链接接收组件")
        embedded = {n.replace(chr(92), "/"): n for n in archive.toc}
        for filename in expected:
            data = archive.extract(embedded["ysy/web/" + filename])
            if data != (WEB / filename).read_bytes():
                raise RuntimeError("内置网页资源不一致：" + filename)
        for component in (
            "license_tool",
            "license_guard",
            "machine_code_tool",
            "license_private_key.pem",
            "license.cert",
            "machine_code.txt",
        ):
            if component in names:
                raise RuntimeError(f"发现旧授权组件：{component}")
        target = output / exe.name
        staged = output / (exe.name + ".new")
        shutil.copyfile(exe, staged)
        staged.replace(target)
        print("Build verified:", target, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
