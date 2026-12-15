"""Driver contract shared by the Windows helper and the fake driver used in tests."""
from __future__ import annotations

from typing import Any


class DriverError(Exception):
    """An expected driver failure the model or person can act on."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class Driver:
    name = "base"

    def info(self) -> dict[str, Any]:
        return {"name": self.name, "available": True, "detail": ""}

    def list_apps(self) -> list[dict[str, Any]]:
        """Running apps: app_ref, name, identity, exe, pid, windows (count)."""
        raise NotImplementedError

    def list_windows(self, app_ref: str) -> list[dict[str, Any]]:
        """Windows of one app: win_ref, hwnd, app_ref, title, app, identity, exe, pid, bounds, minimized,
        visible, foreground."""
        raise NotImplementedError

    def observe(self, win: dict[str, Any], out_path: str, *, ax: bool = False, zoom: list[int] | None = None,
                max_long_edge: int = 1600, max_image_bytes: int = 2_097_152, max_elements: int = 120,
                max_depth: int = 10) -> dict[str, Any]:
        """Write the window screenshot and return capture metadata plus an optional accessibility tree."""
        raise NotImplementedError

    def dispatch(self, win: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch one action. Coordinates have already been mapped to physical screen pixels."""
        raise NotImplementedError

    def dispatch_batch(self, win: dict[str, Any], steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Run consecutive actions, stopping at the first failure. Each step is {"action", "args"}."""
        results: list[dict[str, Any]] = []
        for step in steps:
            try:
                self.dispatch(win, str(step["action"]), dict(step.get("args") or {}))
                results.append({"ok": True, "dispatched": True, "action": step["action"]})
            except DriverError as exc:
                results.append({"ok": False, "code": exc.code, "message": exc.message, "action": step["action"]})
                break
        return results

    def consent(self, app: dict[str, Any]) -> dict[str, Any]:
        """Ask the person to approve this app/task. Drivers without a dialog answer deny."""
        return {"choice": "deny"}
