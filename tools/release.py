"""组装并在隔离目录重新验收 Windows 客户端。只允许预定文件，不递归收集 dist。"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy import APP_NAME, VERSION

ROOT = Path(__file__).resolve().parents[1]


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("exe", type=Path)
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    if os.name != "nt":
        p.error("Windows only")
    out = args.destination.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source = args.exe.resolve()
    expected = APP_NAME + ".exe"
    if source.name != expected:
        raise ValueError(f"请选择 {expected}。")
    digest = checksum(source)
    # 7.x 检查更新只匹配这个文件名。HTTP 版在标题、发行说明及 EXE 名称中标识。
    filename = f"YuShiYue-v{VERSION}-Windows-x64.zip"
    content = {
        expected: source,
        "快速使用.md": ROOT / "docs" / "快速使用.md",
        "版本说明.md": ROOT / "CHANGELOG.md",
    }
    with tempfile.TemporaryDirectory(prefix="yu-验证 ", dir=out, ignore_cleanup_errors=True) as scratch:
        working = Path(scratch)
        # The EXE must run alone before the remaining documents are copied.
        staged = working / filename
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, path in content.items():
                archive.write(path, name)
            archive.writestr(
                "SHA256SUMS.txt",
                "".join(f"{checksum(file)}  {name}\n" for name, file in content.items()).encode(
                    "utf-8-sig"
                ),
            )
        checked = {}
        with zipfile.ZipFile(staged) as archive:
            if archive.testzip() is not None or set(archive.namelist()) != set(content) | {
                "SHA256SUMS.txt"
            }:
                raise RuntimeError("发布边界异常。")
            extracted = Path(archive.extract(expected, working))
            if checksum(extracted) != digest:
                raise RuntimeError("EXE 校验失败。")
            for mode in ("self-test", "window-test"):
                where = working / (mode + ".json")
                subprocess.run(
                    [str(extracted), "--" + mode, str(where)], check=True, timeout=95, cwd=working
                )
                result = json.loads(where.read_text("utf8"))
                if result.get("ok") is not True or result.get("version") != VERSION:
                    raise RuntimeError("程序自检失败。")
                checked[mode] = result
        package_digest = checksum(staged)
        staged.replace(out / filename)
    (out / (filename + ".sha256")).write_text(f"{package_digest}  {filename}\n", encoding="ascii")
    print(
        json.dumps(
            {
                "archive": filename,
                "archive_size": (out / filename).stat().st_size,
                "sha256": package_digest,
                "executable_sha256": digest,
                "checks": checked,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
