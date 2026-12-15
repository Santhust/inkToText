"""Pure predicate for Qt-log suppression. Kept Qt-free so it stays unit
testable headless (installing the handler itself lives in main.py).

The suppressed warning comes from Qt's Wayland plugin when the compositor
keeps sending tablet frames after proximity_out; the frames are discarded
before they ever reach the app, so filtering the log line is the only
app-side remedy until upstream stops sending them.
"""
from __future__ import annotations

SUPPRESSED_CATEGORY = "qt.qpa.wayland"
SUPPRESSED_MESSAGE = "Can't send tablet event with no proximity surface, ignoring"


def is_suppressed_tablet_warning(category: str | None, message: str) -> bool:
    return category == SUPPRESSED_CATEGORY and message.strip() == SUPPRESSED_MESSAGE
