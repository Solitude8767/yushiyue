"""Offline Windows ABI probe. The clipboard API is a private fake backed by real
GlobalAlloc/GlobalLock memory. No process clipboard, WeChat client or screen is used.
"""

from __future__ import annotations

import ctypes as c
import json
import os
import sys
import time
from ctypes import wintypes as w
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy.clipboard import CF_UNICODETEXT, VenueClipboard
from ysy.intake import LinkInbox
from ysy.model import HOST, Problem


def require(condition, why):
    if not condition:
        raise RuntimeError(why)


def probe():
    source = VenueClipboard()
    kernel = source.kernel
    alloc = kernel.GlobalAlloc
    alloc.argtypes, alloc.restype = [w.UINT, c.c_size_t], w.HANDLE
    free = kernel.GlobalFree
    free.argtypes, free.restype = [w.HANDLE], w.HANDLE
    require(c.sizeof(c.c_wchar) == 2, "requires Windows UTF-16")

    class SyntheticBoard:
        seq = 20
        reads = 0
        busy = 0
        opened = False
        handle = None
        is_text = True

        def copy(self, text, is_text=True):
            require(not self.opened, "buffer still in use")
            self.dispose()
            self.is_text = is_text
            raw = (text + "\0").encode("utf-16-le")
            self.handle = alloc(0x42, len(raw))
            require(self.handle, "allocation")
            ptr = kernel.GlobalLock(self.handle)
            require(ptr, "lock test data")
            c.memmove(ptr, raw, len(raw))
            kernel.GlobalUnlock(self.handle)
            self.seq += 1

        def GetClipboardSequenceNumber(self):
            return self.seq

        def OpenClipboard(self, owner):
            require(owner is None and not self.opened, "no window needed for read")
            if self.busy:
                self.busy -= 1
                return False
            self.opened = True
            return True

        def IsClipboardFormatAvailable(self, fmt):
            require(self.opened and fmt == CF_UNICODETEXT, "unexpected format")
            return self.is_text

        def GetClipboardData(self, fmt):
            require(self.opened and fmt == CF_UNICODETEXT, "not opened")
            self.reads += 1
            return self.handle

        def CloseClipboard(self):
            require(self.opened, "not opened")
            self.opened = False
            return True

        def dispose(self):
            if self.handle:
                require(not free(self.handle), "failed to release simulated data")
                self.handle = None

    board = SyntheticBoard()
    # No calls are made to the real user32 clipboard, even when a test fails.
    source.user = board

    def wait_until(t):
        until = time.monotonic() + 2
        while time.monotonic() < until:
            snap = box.status(t)
            if snap["state"] != "waiting":
                return snap
            time.sleep(0.01)
        raise TimeoutError("test import did not complete")

    url = f"https://{HOST}/weixinordernewv7.aspx?wxkey=DEMO%2BVALUE%3D&lxbh=A&orderdate=2027-01-03"
    box = LinkInbox(source, wait=5, life=8, interval=0.02)
    begin = {"action": "next", "confirm_import": True}
    try:
        board.copy("old data")
        ticket = box.begin(begin)["ticket"]
        time.sleep(0.1)
        require(not board.reads and box.status(ticket)["state"] == "waiting", "old value imported")
        board.busy = 2
        board.copy(url + "#wechat_redirect")
        ready = wait_until(ticket)
        require(
            ready["state"] == "ready" and ready["hall"] == "A" and ready["date"] == "2027-01-03",
            "wrong metadata",
        )
        require(box.link.key == "DEMO+VALUE=" and "DEMO" not in json.dumps(ready), "wrong key")
        board.copy("ignored text")
        time.sleep(0.1)
        require(board.reads == 1, "unexpected second read")
        box.forget(ticket)
        ticket = box.begin(begin)["ticket"]
        board.copy("无关的文字，不是场馆链接")
        require(wait_until(ticket)["state"] == "error" and not box.link, "accepted unrelated text")
        board.copy(url)
        time.sleep(0.1)
        require(board.reads == 2, "read after invalid content")
        box.forget(ticket)
        current = {"action": "current", "confirm_import": True}
        accepted = box.begin(current)
        require(accepted["state"] == "ready" and box.link.key == "DEMO+VALUE=", "current value")
        box.forget(accepted["ticket"])
        ticket = box.begin(begin)["ticket"]
        box.forget(ticket)
        board.copy(url)
        time.sleep(0.1)
        require(board.reads == 3, "read after cancellation")
        for data, kind in [
            (f"https://{HOST}/intro?lxbh=A", True),
            ("image", False),
            ("invalid", True),
            (url + "X" * 8200, True),
        ]:
            board.copy(data, is_text=kind)
            try:
                box.begin(current)
            except Problem:
                require(not board.opened and not box.link, "remaining open")
            else:
                raise RuntimeError("invalid input accepted")
        return dict(
            ok=True,
            windows_memory=True,
            clipboard="simulated",
            user_clipboard_access=False,
            old_ignored=True,
            key_exact=True,
            one_shot=True,
            unrelated_rejected=True,
            current=True,
            cancelled=True,
            invalid_rejected=True,
            transient_busy_recovered=True,
        )
    finally:
        box.close()
        board.dispose()


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Windows only")
    print(json.dumps(probe()))
