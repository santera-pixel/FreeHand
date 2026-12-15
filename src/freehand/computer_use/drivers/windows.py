"""Windows driver: a PowerShell/.NET helper for window discovery, UIA, capture and input."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .base import Driver, DriverError

HELPER_DIR = Path(__file__).resolve().parent.parent
HELPER = HELPER_DIR / "win_helper.ps1"


def app_ref(identity: str) -> str:
    return "app_" + hashlib.sha1(identity.lower().encode("utf-8")).hexdigest()[:10]


def win_ref(hwnd: int) -> str:
    return "win_" + format(int(hwnd), "x")


def _ints(value: Any) -> list[int]:
    if value is None:
        return []
    return [int(v) for v in (value if isinstance(value, list) else [value])]


def _list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _window(raw: Any) -> dict[str, Any]:
    w = dict(raw or {})
    hwnd = int(w.get("hwnd") or 0)
    identity = str(w.get("identity") or w.get("exe") or w.get("app") or "")
    return {"win_ref": win_ref(hwnd), "hwnd": hwnd, "app_ref": app_ref(identity), "title": str(w.get("title") or ""),
            "app": str(w.get("app") or ""), "identity": identity, "exe": str(w.get("exe") or ""),
            "pid": int(w.get("pid") or 0), "bounds": _ints(w.get("bounds")), "minimized": bool(w.get("minimized")),
            "visible": bool(w.get("visible", True)), "foreground": bool(w.get("foreground"))}


class WindowsDriver(Driver):
    name = "windows"

    def _run(self, request: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
        if not HELPER.is_file():
            raise DriverError("DRIVER_UNAVAILABLE", "the Windows helper is missing: " + str(HELPER))
        exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell"
        argv = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(HELPER)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(argv, input=json.dumps(request, ensure_ascii=False), text=True, encoding="utf-8",
                                  capture_output=True, timeout=timeout, cwd=str(HELPER_DIR), creationflags=flags)
        except subprocess.TimeoutExpired:
            raise DriverError("DRIVER_TIMEOUT", "the Windows helper did not answer within " + str(int(timeout)) + "s") from None
        except OSError as exc:
            raise DriverError("DRIVER_UNAVAILABLE", "could not start PowerShell: " + str(exc)) from None
        data: dict[str, Any] | None = None
        for line in reversed((proc.stdout or "").splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    parsed = json.loads(line)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    data = parsed
                    break
        if data is None:
            tail = ((proc.stderr or "") + " " + (proc.stdout or "")).strip().replace("\n", " ")[-400:]
            raise DriverError("DRIVER_ERROR", "the Windows helper returned no result: " + (tail or "no output"))
        if not data.get("ok"):
            raise DriverError(str(data.get("code") or "DRIVER_ERROR"), str(data.get("message") or "the Windows helper failed"))
        return data

    def info(self) -> dict[str, Any]:
        return {"name": "windows", "available": True, "detail": "Windows UIA helper via PowerShell"}

    def list_windows(self, ref: str) -> list[dict[str, Any]]:
        data = self._run({"cmd": "list"})
        out = []
        for raw in _list(data.get("windows")):
            w = _window(raw)
            if w["app_ref"] == ref:
                out.append(w)
        return out

    def list_apps(self) -> list[dict[str, Any]]:
        data = self._run({"cmd": "list"})
        groups: dict[str, dict[str, Any]] = {}
        for raw in _list(data.get("windows")):
            w = _window(raw)
            key = w["identity"]
            if not key:
                continue
            if key not in groups:
                groups[key] = {"app_ref": w["app_ref"], "name": w["app"], "identity": key, "exe": w["exe"],
                               "pid": w["pid"], "windows": 0}
            groups[key]["windows"] += 1
        return sorted(groups.values(), key=lambda a: str(a["name"]).lower())

    def observe(self, win: dict[str, Any], out_path: str, *, ax: bool = False, zoom: list[int] | None = None,
                max_long_edge: int = 1600, max_image_bytes: int = 2_097_152, max_elements: int = 120,
                max_depth: int = 10) -> dict[str, Any]:
        data = self._run({"cmd": "observe", "hwnd": win["hwnd"], "out": str(out_path), "ax": bool(ax),
                          "zoom": list(zoom) if zoom else None, "max_edge": int(max_long_edge),
                          "max_bytes": int(max_image_bytes), "max_elements": int(max_elements), "max_depth": int(max_depth)})
        elements = []
        for el in _list(data.get("ax")):
            if not isinstance(el, dict):
                continue
            elements.append({"path": _ints(el.get("path")), "role": str(el.get("role") or ""),
                             "name": str(el.get("name") or ""), "value": str(el.get("value") or ""),
                             "enabled": bool(el.get("enabled", True)), "bounds": _ints(el.get("bounds")),
                             "patterns": [str(p) for p in _list(el.get("patterns"))]})
        return {"window": _window(data.get("window")), "image_size": _ints(data.get("image_size")),
                "source_size": _ints(data.get("source_size")), "crop": _ints(data.get("crop")),
                "capture_mode": str(data.get("capture_mode") or ""), "ax": elements}

    def dispatch(self, win: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("_expect_hwnd") not in (None, win.get("hwnd")):
            raise DriverError("WINDOW_NOT_FOUND", "the window is no longer the one you observed")
        request: dict[str, Any] = {"cmd": "action", "hwnd": win["hwnd"], "action": action,
                                   "route": args.get("route") or "background",
                                   "mods": args.get("modifiers") or args.get("mods") or [],
                                   "_expect_bounds": args.get("_expect_bounds")}
        for key in ("screen", "screen_from", "screen_to", "button", "count", "direction", "amount", "text", "keys",
                    "repeat", "path"):
            if key in args:
                request[key] = args[key]
        data = self._run(request)
        return {"dispatched": bool(data.get("dispatched", True)), "action": action}
