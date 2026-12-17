"""One explicit Windows copy → one venue link. No hooks, clipboard history, writes or app access."""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

from .model import HOST, Problem, check, venue_link

CF_UNICODETEXT = 13
ORIGIN = re.compile(r"^\s*\ufeff?\s*https?://" + re.escape(HOST) + r"(?::(?:80|443))?(?:[/?]|$)", re.I)
NO_LINK = "未收到本馆的预约链接。接收已停止，请重新选择「等我复制」或手动粘贴。"
BUSY = "剪贴板暂时被占用，请点击「已复制」重试或手动粘贴。"


class ClipboardBusy(Exception):
    """Open failed, no clipboard content has been accessed."""


class VenueClipboard:
    """Small native adapter. Its public read method can only return a parsed VenueLink."""

    def __init__(self):
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        for function, args, ret in (
            (self.user.GetClipboardSequenceNumber, [], wintypes.DWORD),
            (self.user.OpenClipboard, [wintypes.HWND], wintypes.BOOL),
            (self.user.CloseClipboard, [], wintypes.BOOL),
            (self.user.IsClipboardFormatAvailable, [wintypes.UINT], wintypes.BOOL),
            (self.user.GetClipboardData, [wintypes.UINT], wintypes.HANDLE),
            (self.kernel.GlobalSize, [wintypes.HANDLE], ctypes.c_size_t),
            (self.kernel.GlobalLock, [wintypes.HANDLE], ctypes.c_void_p),
            (self.kernel.GlobalUnlock, [wintypes.HANDLE], wintypes.BOOL),
        ):
            function.argtypes, function.restype = args, ret

    def sequence(self):
        number = self.user.GetClipboardSequenceNumber()
        check(number, "Windows 剪贴板不可用，请使用手动粘贴。", 409)
        return number

    def receive(self, expected):
        # Don't open the clipboard until the user has requested this specific import.
        if not self.user.OpenClipboard(None):
            raise ClipboardBusy
        try:
            check(self.sequence() == expected, "复制内容已改变，请重新复制预约链接。", 409)
            check(self.user.IsClipboardFormatAvailable(CF_UNICODETEXT), NO_LINK)
            handle = self.user.GetClipboardData(CF_UNICODETEXT)
            check(handle, NO_LINK)
            length = self.kernel.GlobalSize(handle) // ctypes.sizeof(ctypes.c_wchar)
            check(1 < length <= 65536, NO_LINK)
            address = self.kernel.GlobalLock(handle)
            check(address, BUSY, 409)
            try:
                # Reject unrelated content before copying a full string. Handle Windows
                # padding and stop at the first NUL; never read past the allocation.
                def part(n):
                    return ctypes.wstring_at(address, min(n, length))

                check(ORIGIN.match(part(48).partition("\0")[0]), NO_LINK)
                text, end, _ = part(8193).partition("\0")
                check(end, "链接过长或不完整，请从场馆页面重新复制。")
                return venue_link(text)
            except UnicodeError, ValueError, OSError:
                raise Problem(NO_LINK) from None
            finally:
                self.kernel.GlobalUnlock(handle)
        finally:
            self.user.CloseClipboard()
