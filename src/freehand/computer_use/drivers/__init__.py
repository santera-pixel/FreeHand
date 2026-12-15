"""Platform drivers for computer use."""
from __future__ import annotations

import os

from .base import DriverError


def load_driver(name: str | None = None):
    """Return the configured driver. ``FREEHAND_CUA_DRIVER=fake`` is for tests and offline development."""
    chosen = (name or os.environ.get("FREEHAND_CUA_DRIVER") or "").strip().lower()
    if chosen == "fake":
        from .fake import FakeDriver
        return FakeDriver()
    if os.name == "nt":
        from .windows import WindowsDriver
        return WindowsDriver()
    raise DriverError("DRIVER_UNAVAILABLE",
                      "Computer Use has no driver for this platform yet; Windows 11 is supported first.")
