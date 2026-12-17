"""Real 120-second wait using a change counter in memory, not the Windows clipboard."""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy.intake import WAIT_SECONDS, LinkInbox
from ysy.model import Problem


class NeverChanged:
    calls = 0
    reads = 0

    def sequence(self):
        self.calls += 1
        return 91

    def receive(self, _):
        self.reads += 1
        raise AssertionError("old text must stay unread")


board = NeverChanged()
inbox = LinkInbox(board)
start = time.monotonic()
try:
    ticket = inbox.begin({"action": "next", "confirm_import": True})["ticket"]
    inbox.thread.join(WAIT_SECONDS + 10)
    elapsed = time.monotonic() - start
    code = None
    try:
        inbox.status(ticket)
    except Problem as error:
        code = error.code
    count = board.calls
    time.sleep(0.6)
    ok = (
        code == 410
        and not inbox.thread.is_alive()
        and not board.reads
        and board.calls == count
        and WAIT_SECONDS - 0.5 <= elapsed <= WAIT_SECONDS + 10
        and not inbox.link
    )
    print(
        json.dumps(
            dict(
                limit=WAIT_SECONDS,
                elapsed=round(elapsed, 3),
                reads=board.reads,
                sequence_checks=board.calls,
                finished=not inbox.thread.is_alive(),
                status=code,
                ok=ok,
            )
        )
    )
    sys.exit(0 if ok else 1)
finally:
    inbox.close()
