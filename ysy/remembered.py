"""One optional, user-supplied venue key. No discovery of accounts, browsers or other apps.

Only the Windows desktop has a slot. The caller serializes actions under LinkInbox.lock.
The fixed-size public header holds just an expiry policy and a random version marker.
It is bound to the sealed payload; no unsealing when merely checking availability.
"""

from __future__ import annotations

import ctypes
import os
import secrets
import stat
import struct
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .model import CN, HOST, Problem, check, wxkey

_MAGIC = b"YQK1"
_HEADER = struct.Struct(">4sQB16s")
_CONTEXT = b"YuShiYue/venue-key/1/" + HOST.encode("ascii") + b"\0"
_LIMIT = 16_384
_DAYS = (1, 7)
_INVALID = "本机密钥不可用。请忘记后重新导入，不会尝试其他账号。"
_STALE = "保存记录已变化，请重新确认。"
_BLOCKED = "Windows 无法保护这条密钥，未保存。请继续使用本次导入。"


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _protect(data: bytes, header: bytes, *, opening: bool) -> bytes:
    """Current-user DPAPI only. Purpose binding is not a second password."""
    if os.name != "nt":
        raise OSError("Windows is required")
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    fn = lib.CryptUnprotectData if opening else lib.CryptProtectData
    ref = ctypes.POINTER(_Blob)
    # Description, reserved and UI prompt are always NULL.
    fn.argtypes = [ref, ctypes.c_void_p, ref, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ref]
    fn.restype = ctypes.c_int
    purpose = _CONTEXT + header
    buf = ctypes.create_string_buffer(data)
    extra = ctypes.create_string_buffer(purpose)
    src = _Blob(len(data), ctypes.addressof(buf))
    ent = _Blob(len(purpose), ctypes.addressof(extra))
    dest = _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN, never use CRYPTPROTECT_LOCAL_MACHINE.
        if not fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 1, ctypes.byref(dest)):
            raise OSError("DPAPI")
        if not dest.data or not 0 < dest.size <= _LIMIT:
            raise ValueError("size")
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.memset(ctypes.addressof(buf), 0, len(buf))
        if dest.data:
            ctypes.memset(dest.data, 0, dest.size)
            release(dest.data)


class RememberedKey:
    """No generic read or write API. The slot lives only in the app's own data directory."""

    def __init__(self, root, *, clock=time.time):
        self.path = Path(root) / "venue-key.v1.dpapi"
        self.clock = clock

    def _read_header(self):
        st = self.path.lstat()
        if (
            not stat.S_ISREG(st.st_mode)
            or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError
        if not _HEADER.size < st.st_size <= _LIMIT:
            raise ValueError
        with self.path.open("rb", buffering=0) as reader:
            header = reader.read(_HEADER.size)
        magic, start, days, tag = _HEADER.unpack(header)
        if magic != _MAGIC or days not in _DAYS or start > self.clock():
            raise ValueError
        return header, start + days * 86400, tag.hex()

    def status(self):
        try:
            _, expiry, tag = self._read_header()
            if expiry <= self.clock():
                self.path.unlink(missing_ok=True)
                return {"state": "empty", "expired": True}
            return {
                "state": "ready",
                "id": tag,
                "expires": expiry,
                "until": datetime.fromtimestamp(expiry, CN).strftime("%Y-%m-%d %H:%M"),
            }
        except FileNotFoundError:
            return {"state": "empty"}
        except OSError, ValueError, OverflowError, struct.error:
            return {"state": "unreadable"}

    def save(self, key, days, replace_id=None):
        check(type(days) is int and days in _DAYS, "请选 1 天或 7 天。")
        current = self.status()
        check(current["state"] != "unreadable", _INVALID, 409)
        check(current.get("id") == replace_id, _STALE, 409)
        check(type(key) is str and wxkey(key) == key, "请重新检查后再保存。")
        tmp = None
        try:
            header = _HEADER.pack(_MAGIC, int(self.clock()), days, secrets.token_bytes(16))
            plain = _CONTEXT + header + key.encode("ascii")
            sealed = _protect(plain, header, opening=False)
            if not sealed or len(sealed) + len(header) > _LIMIT:
                raise ValueError
            # Check that this account can restore the new record before replacing the last one.
            if not secrets.compare_digest(_protect(sealed, header, opening=True), plain):
                raise ValueError
            with tempfile.NamedTemporaryFile(
                dir=self.path.parent, prefix=".ys-key-", suffix=".tmp", delete=False
            ) as out:
                tmp = Path(out.name)
                out.write(header + sealed)
                out.flush()
                os.fsync(out.fileno())
            # A failed save must not silently overwrite a previously working record.
            os.replace(tmp, self.path)
            tmp = None
        except OSError, ValueError, OverflowError, struct.error:
            raise Problem(_BLOCKED, 409) from None
        finally:
            if tmp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
        info = self.status()
        check(info["state"] == "ready", "无法确认本机保存结果，请检查储存权限。", 409)
        return info

    def recall(self, expected_id):
        info = self.status()
        check(info["state"] != "empty", "没有可复用的本机密钥，可能已过期。请重新导入。", 410)
        check(info["state"] == "ready", _INVALID, 409)
        check(expected_id == info["id"], _STALE, 409)
        try:
            header, expiry, tag = self._read_header()
            if tag != expected_id or expiry <= self.clock():
                raise ValueError
            with self.path.open("rb") as saved:
                packet = saved.read(_LIMIT + 1)
            if len(packet) > _LIMIT or not packet.startswith(header):
                raise ValueError
            raw = _protect(packet[_HEADER.size :], header, opening=True)
            prefix = _CONTEXT + header
            if not raw.startswith(prefix):
                raise ValueError
            key = raw[len(prefix) :].decode("ascii")
            if wxkey(key) != key:
                raise ValueError
        except Problem, OSError, ValueError, OverflowError, struct.error:
            raise Problem(_INVALID, 409) from None
        remaining = expiry - self.clock()
        check(remaining > 0, "本机密钥已到保存期限，请重新导入。", 410)
        return key, remaining

    def erase(self, expected_id):
        status = self.status()
        check(status.get("id") == expected_id or status["state"] == "empty", _STALE, 409)
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise Problem("未能删除本机保存记录，请检查目录权限。", 409) from None
        return {"state": "empty"}
