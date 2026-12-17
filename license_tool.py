from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from tkinter import Tk, filedialog, messagebox, simpledialog

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


APP_ID = "羽时约.exe"
MACHINE_CODE_PATTERN = re.compile(r"[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{8}){7}")


def canonical_json(data: dict) -> bytes:
    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def load_private_key(path: Path) -> Ed25519PrivateKey:
    data = path.read_bytes()
    key = serialization.load_pem_private_key(data, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("私钥不是 Ed25519 格式。")
    return key


def generate_keys(args) -> int:
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()

    private_path = Path(args.private_key)
    public_path = Path(args.public_key)
    private_path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )

    raw_public = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    print(f"私钥已生成：{private_path}")
    print(f"公钥已生成：{public_path}")
    print("用于嵌入主程序的公钥 Base64：")
    print(base64.b64encode(raw_public).decode("ascii"))
    return 0


def issue_license(args) -> int:
    private_key = load_private_key(Path(args.private_key))
    today = dt.date.today().isoformat()

    payload = {
        "schema": 1,
        "app_id": APP_ID,
        "licensee": args.licensee,
        "machine_code": args.machine_code.strip().upper(),
        "issued_at": today,
        "not_before": args.not_before or today,
        "expires_at": args.expires,
        "features": args.features,
    }
    signature = private_key.sign(canonical_json(payload))
    certificate = {
        "payload": payload,
        "signature": base64.b64encode(signature).decode("ascii"),
    }

    output = Path(args.output)
    output.write_text(
        json.dumps(certificate, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"授权证书已生成：{output}")
    print(f"授权对象：{args.licensee}")
    print(f"机器码：{payload['machine_code']}")
    print(f"到期日：{args.expires}")
    return 0


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def extract_machine_code(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="ignore")
    match = MACHINE_CODE_PATTERN.search(text)
    if not match:
        raise ValueError("机器码文本文件中未找到合法机器码。")
    return match.group(0).upper()


class GuiArgs:
    def __init__(
        self,
        private_key: str,
        machine_code: str,
        expires: str,
        licensee: str,
        features: list[str],
        output: str,
        not_before: str = "",
    ):
        self.private_key = private_key
        self.machine_code = machine_code
        self.expires = expires
        self.licensee = licensee
        self.features = features
        self.output = output
        self.not_before = not_before


def run_gui() -> int:
    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)

    try:
        messagebox.showinfo(
            "授权证书生成工具",
            "请先选择私钥文件 license_private_key.pem。",
            parent=root,
        )
        private_key_path = filedialog.askopenfilename(
            title="请选择私钥文件 license_private_key.pem",
            filetypes=[
                ("PEM 私钥", "*.pem"),
                ("所有文件", "*.*"),
            ],
            parent=root,
        )
        if not private_key_path:
            return 1

        messagebox.showinfo(
            "授权证书生成工具",
            "请选择目标设备生成的 machine_code.txt。",
            parent=root,
        )
        machine_code_path = filedialog.askopenfilename(
            title="请选择机器码文本 machine_code.txt",
            filetypes=[
                ("机器码文本", "*.txt"),
                ("所有文件", "*.*"),
            ],
            parent=root,
        )
        if not machine_code_path:
            return 1

        machine_code = extract_machine_code(Path(machine_code_path))
        expires = simpledialog.askstring(
            "授权到期日",
            "请输入授权到期日，格式 YYYY-MM-DD：",
            initialvalue="2026-12-31",
            parent=root,
        )
        if not expires:
            return 1
        dt.date.fromisoformat(expires)

        licensee = simpledialog.askstring(
            "授权对象",
            "请输入授权对象名称：",
            initialvalue="Licensed User",
            parent=root,
        ) or "Licensed User"

        output_path = get_app_dir() / "license.cert"
        args = GuiArgs(
            private_key=private_key_path,
            machine_code=machine_code,
            expires=expires,
            licensee=licensee,
            features=["reserve"],
            output=str(output_path),
        )
        issue_license(args)
        messagebox.showinfo(
            "授权证书生成完成",
            f"授权证书已生成：\n{output_path}\n\n"
            f"授权对象：{licensee}\n"
            f"到期日：{expires}\n\n"
            "请将 license.cert 放到羽时约.exe 同目录，或在程序启动时选择该证书。",
            parent=root,
        )
        return 0
    except Exception as exc:
        messagebox.showerror("授权证书生成失败", str(exc), parent=root)
        return 1
    finally:
        root.destroy()


def show_public_key(args) -> int:
    private_key = load_private_key(Path(args.private_key))
    raw_public = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    print(base64.b64encode(raw_public).decode("ascii"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="羽时约授权密钥和证书工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    gen = subparsers.add_parser("gen-keys", help="生成 Ed25519 私钥和公钥。")
    gen.add_argument("--private-key", default="license_private_key.pem")
    gen.add_argument("--public-key", default="license_public_key.pem")
    gen.set_defaults(func=generate_keys)

    pub = subparsers.add_parser("show-public-key", help="输出可嵌入主程序的公钥 Base64。")
    pub.add_argument("--private-key", default="license_private_key.pem")
    pub.set_defaults(func=show_public_key)

    issue = subparsers.add_parser("issue", help="签发授权证书。")
    issue.add_argument("--private-key", default="license_private_key.pem")
    issue.add_argument("--machine-code", required=True)
    issue.add_argument("--expires", required=True, help="到期日，格式 YYYY-MM-DD。")
    issue.add_argument("--licensee", default="Licensed User")
    issue.add_argument("--not-before", default="")
    issue.add_argument("--features", nargs="+", default=["reserve"])
    issue.add_argument("--output", default="license.cert")
    issue.set_defaults(func=issue_license)
    return parser


def main() -> int:
    if len(sys.argv) == 1:
        return run_gui()

    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
