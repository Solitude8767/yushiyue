from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import winreg
from pathlib import Path


def read_registry_value(root, path: str, name: str) -> str:
    try:
        with winreg.OpenKey(root, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value).strip()
    except OSError:
        return ""


def run_powershell(command: str) -> str:
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (completed.stdout or "").strip()


def get_machine_components() -> dict[str, str]:
    components = {
        "platform": platform.platform(),
        "machine_guid": read_registry_value(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            "MachineGuid",
        ),
        "bios_serial": run_powershell(
            "(Get-CimInstance Win32_BIOS).SerialNumber"
        ),
        "baseboard_serial": run_powershell(
            "(Get-CimInstance Win32_BaseBoard).SerialNumber"
        ),
        "system_uuid": run_powershell(
            "(Get-CimInstance Win32_ComputerSystemProduct).UUID"
        ),
        "cpu_id": run_powershell(
            "(Get-CimInstance Win32_Processor | Select-Object -First 1).ProcessorId"
        ),
    }
    return {
        key: " ".join(str(value).strip().split())
        for key, value in components.items()
        if str(value).strip()
    }


def calculate_machine_code() -> tuple[str, dict[str, str]]:
    components = get_machine_components()
    canonical = json.dumps(
        components,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest().upper()
    grouped = "-".join(digest[i : i + 8] for i in range(0, 64, 8))
    return grouped, components


def get_output_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="计算当前 Windows 设备机器码。")
    parser.add_argument(
        "--json",
        action="store_true",
        help="输出 JSON，包含机器码和参与计算的组件。",
    )
    args = parser.parse_args()

    machine_code, components = calculate_machine_code()
    if args.json:
        print(json.dumps({
            "machine_code": machine_code,
            "components": components,
        }, ensure_ascii=False, indent=2))
    else:
        output_path = get_output_dir() / "machine_code.txt"
        output_path.write_text(
            f"当前设备机器码：\n{machine_code}\n",
            encoding="utf-8",
        )
        print("当前设备机器码：")
        print(machine_code)
        print()
        print(f"机器码已保存到：{output_path}")
        print()
        input("请复制机器码后按 Enter 键关闭窗口...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
