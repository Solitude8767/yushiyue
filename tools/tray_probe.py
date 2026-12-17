"""Opt-in Windows notification-area check, no capture, only this application's tray icon."""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ysy.desktop import Desktop
from ysy.store import Store

with tempfile.TemporaryDirectory() as root:
    db = Store(root)
    app = Desktop(db)
    app.window = Mock()
    try:
        app.start_tray()
        result = {"registered": app.tray_ok.wait(5)}
        if result["registered"]:
            app.action("tray")
            app.restore()
        result["hide_requested"] = app.window.hide.called
        result["show_requested"] = app.window.show.called
    finally:
        app.shutdown()
        result["tray_loop_stopped"] = not app.tray_thread.is_alive()
        db.close()
print(json.dumps(result))
sys.exit(0 if all(result.values()) else 1)
