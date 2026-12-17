from __future__ import annotations

import base64
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from machine_code_tool import calculate_machine_code


APP_ID = "羽时约.exe"
PUBLIC_KEY_B64 = "iNZuiTUUS/semzbiFgTpZN4B8ptPu50P6PLj9xk3HFg="
LICENSE_FILENAME = "license.cert"


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def canonical_json(data: dict[str, Any]) -> bytes:
    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def verify_license(license_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    machine_code, components = calculate_machine_code()
    path = Path(license_path) if license_path else get_app_dir() / LICENSE_FILENAME

    if not path.exists():
        return {
            "ok": False,
            "reason": "未找到授权证书。",
            "message": f"未找到授权证书：{path}",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    try:
        certificate = json.loads(path.read_text(encoding="utf-8"))
        payload = certificate["payload"]
        signature = base64.b64decode(certificate["signature"])
    except Exception as exc:
        return {
            "ok": False,
            "reason": "授权证书格式错误。",
            "message": f"授权证书格式错误：{exc}",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    try:
        public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))
        public_key.verify(signature, canonical_json(payload))
    except (InvalidSignature, ValueError, TypeError) as exc:
        return {
            "ok": False,
            "reason": "授权证书签名无效。",
            "message": f"授权证书签名无效：{exc}",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    if payload.get("app_id") != APP_ID:
        return {
            "ok": False,
            "reason": "授权证书不属于当前程序。",
            "message": "授权证书不属于当前程序。",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    licensed_machine = str(payload.get("machine_code", "")).strip().upper()
    if licensed_machine != machine_code:
        return {
            "ok": False,
            "reason": "机器码不匹配。",
            "message": "授权证书绑定的机器码与当前设备不匹配。",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    today = dt.date.today()
    try:
        not_before = dt.date.fromisoformat(payload.get("not_before") or "1970-01-01")
        expires_at = dt.date.fromisoformat(payload["expires_at"])
    except Exception as exc:
        return {
            "ok": False,
            "reason": "授权期限格式错误。",
            "message": f"授权期限格式错误：{exc}",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    if today < not_before:
        return {
            "ok": False,
            "reason": "授权尚未生效。",
            "message": f"授权尚未生效，生效日期：{not_before.isoformat()}",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    if today > expires_at:
        return {
            "ok": False,
            "reason": "授权已过期。",
            "message": f"授权已过期，到期日：{expires_at.isoformat()}",
            "machine_code": machine_code,
            "license_path": str(path),
        }

    return {
        "ok": True,
        "message": "授权检查通过。",
        "machine_code": machine_code,
        "license_path": str(path),
        "payload": payload,
        "components": components,
    }
