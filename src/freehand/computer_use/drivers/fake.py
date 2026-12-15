"""An offline driver with two apps and three windows for tests and offline development."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Any

from .base import Driver, DriverError


def _png(width: int = 320, height: int = 200, rgb: tuple[int, int, int] = (240, 240, 240)) -> bytes:
    """A small valid RGB PNG; enough for attach tests without an image library."""
    raw = (bytes([0]) + bytes(rgb) * width) * height

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    signature = bytes([137, 80, 78, 71, 13, 10, 26, 10])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return signature + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


class FakeDriver(Driver):
    name = "fake"

    def __init__(self) -> None:
        self.apps = {
            "app_calc": {"app_ref": "app_calc", "name": "Calculator", "identity": "C:/Windows/calc.exe",
                         "exe": "C:/Windows/calc.exe", "pid": 4120, "windows": 2},
            "app_note": {"app_ref": "app_note", "name": "Notepad", "identity": "C:/Windows/notepad.exe",
                         "exe": "C:/Windows/notepad.exe", "pid": 5120, "windows": 1},
        }
        self.windows = {
            "win_a1": {"win_ref": "win_a1", "hwnd": 101, "app_ref": "app_calc", "title": "Calculator",
                       "app": "Calculator", "identity": self.apps["app_calc"]["identity"],
                       "exe": self.apps["app_calc"]["exe"], "pid": 4120, "bounds": [100, 100, 740, 580],
                       "minimized": False, "visible": True, "foreground": True},
            "win_a2": {"win_ref": "win_a2", "hwnd": 102, "app_ref": "app_calc", "title": "Calculator - History",
                       "app": "Calculator", "identity": self.apps["app_calc"]["identity"],
                       "exe": self.apps["app_calc"]["exe"], "pid": 4120, "bounds": [800, 100, 1200, 600],
                       "minimized": False, "visible": True, "foreground": False},
            "win_n1": {"win_ref": "win_n1", "hwnd": 201, "app_ref": "app_note", "title": "Untitled - Notepad",
                       "app": "Notepad", "identity": self.apps["app_note"]["identity"],
                       "exe": self.apps["app_note"]["exe"], "pid": 5120, "bounds": [0, 0, 800, 600],
                       "minimized": False, "visible": True, "foreground": False},
        }
        self.calls: list[tuple[str, Any]] = []
        self.observed: list[dict[str, Any]] = []
        self.resize_after_observe: tuple[int, int] | None = None
        self.consent_response: dict[str, Any] = {"choice": "deny"}
        self.ax_elements = [
            {"path": [0], "role": "button", "name": "Seven", "value": "", "enabled": True,
             "bounds": [10, 20, 60, 80], "patterns": ["Invoke"]},
            {"path": [1], "role": "button", "name": "Plus", "value": "", "enabled": True,
             "bounds": [70, 20, 120, 80], "patterns": ["Invoke"]},
            {"path": [2], "role": "edit", "name": "Display", "value": "0", "enabled": True,
             "bounds": [10, 100, 300, 160], "patterns": ["Value"]},
        ]

    def info(self) -> dict[str, Any]:
        return {"name": "fake", "available": True, "detail": "offline test driver"}

    def consent(self, app: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("consent", dict(app)))
        return dict(self.consent_response)

    def list_apps(self) -> list[dict[str, Any]]:
        self.calls.append(("list_apps", None))
        return [dict(a) for a in self.apps.values()]

    def list_windows(self, app_ref: str) -> list[dict[str, Any]]:
        self.calls.append(("list_windows", app_ref))
        return [dict(w) for w in self.windows.values() if w["app_ref"] == app_ref]

    def window(self, win_ref: str) -> dict[str, Any]:
        if win_ref not in self.windows:
            raise DriverError("WINDOW_NOT_FOUND", f"window {win_ref} is no longer open")
        return self.windows[win_ref]

    def observe(self, win: dict[str, Any], out_path: str, *, ax: bool = False, zoom: list[int] | None = None,
                max_long_edge: int = 1600, max_image_bytes: int = 2_097_152, max_elements: int = 80,
                max_depth: int = 8) -> dict[str, Any]:
        self.calls.append(("observe", {"win": win["win_ref"], "ax": ax, "zoom": zoom}))
        if self.resize_after_observe:
            w, h = self.resize_after_observe
            self.windows[win["win_ref"]]["bounds"] = [win["bounds"][0], win["bounds"][1],
                                                      win["bounds"][0] + w, win["bounds"][1] + h]
            self.resize_after_observe = None
        Path(out_path).write_bytes(_png())
        self.observed.append({"win": win["win_ref"], "ax": ax, "zoom": zoom, "out": out_path})
        bounds = self.windows[win["win_ref"]]["bounds"]
        width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        crop = list(zoom) if zoom else [0, 0, width, height]
        image = [320, 200] if not zoom else [min(320, zoom[2]), min(200, zoom[3])]
        return {"window": dict(self.windows[win["win_ref"]]), "image_size": image, "source_size": [width, height],
                "crop": crop, "capture_mode": "fake", "ax": self.ax_elements[:max_elements] if ax else []}

    def dispatch(self, win: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("dispatch", {"win": win["win_ref"], "action": action, "args": args}))
        live = self.windows.get(win["win_ref"])
        if live is None or (args.get("_expect_hwnd") is not None and args.get("_expect_hwnd") != live["hwnd"]):
            raise DriverError("WINDOW_NOT_FOUND", "the window is no longer open")
        expected = args.get("_expect_bounds")
        if expected is not None and list(expected) != list(live["bounds"]):
            raise DriverError("WINDOW_CHANGED", "the window changed size or position; observe it again")
        if action == "activate":
            for w in self.windows.values():
                w["foreground"] = w["win_ref"] == win["win_ref"]
            return {"dispatched": True, "action": action}
        allowed = {"click", "double_click", "right_click", "middle_click", "move", "drag", "scroll", "type",
                   "key", "paste", "invoke", "set_value"}
        if action not in allowed:
            raise DriverError("UNSUPPORTED_ACTION", f"action {action!r} is not supported by the fake driver")
        if args.get("route") == "system" and not self.windows[win["win_ref"]]["foreground"]:
            raise DriverError("FOREGROUND_REQUIRED", f"{win['title']} is not in the foreground")
        return {"dispatched": True, "action": action}
