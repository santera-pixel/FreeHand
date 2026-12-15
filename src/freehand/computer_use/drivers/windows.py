"""Windows driver: a PowerShell/.NET helper for window discovery, UIA, capture and input."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from freehand.runtime import auth
from .base import Driver, DriverError

HELPER_DIR = Path(__file__).resolve().parent.parent
HELPER = HELPER_DIR / "win_helper.ps1"
SOURCES = [HELPER_DIR / "win32_base.cs", HELPER_DIR / "win32_input.cs", HELPER_DIR / "win32_pointer.cs"]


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


def _ps(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _powershell() -> str:
    return shutil.which("powershell.exe") or shutil.which("powershell") or "powershell"


def _ensure_dll() -> str | None:
    """Compile the Win32 C# helper once per source hash; later helper calls load the DLL instead of compiling."""
    try:
        digest = hashlib.sha256()
        for source in SOURCES:
            digest.update(source.name.encode("utf-8"))
            digest.update(source.read_bytes())
        folder = auth.home() / "cua" / "bin"
        path = folder / ("win32-" + digest.hexdigest()[:12] + ".dll")
        if path.is_file():
            return str(path)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_name(path.stem + ".tmp.dll")
        if tmp.exists():
            tmp.unlink()
        sources = ", ".join(_ps(source) for source in SOURCES)
        script = "Add-Type -Path @(" + sources + ") -OutputAssembly " + _ps(tmp) + " -OutputType Library"
        subprocess.run([_powershell(), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, path)
            return str(path)
    except (OSError, subprocess.SubprocessError):
        pass
    return None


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
        payload = dict(request)
        payload["dll"] = _ensure_dll()
        argv = [_powershell(), "-NoLogo", "-NoProfile", "-NonInteractive", "-Sta", "-ExecutionPolicy", "Bypass",
                "-File", str(HELPER)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(argv, input=json.dumps(payload, ensure_ascii=False), text=True, encoding="utf-8",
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
        return [w for w in (_window(raw) for raw in _list(data.get("windows"))) if w["app_ref"] == ref]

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

    def _request_step(self, win: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("_expect_hwnd") not in (None, win.get("hwnd")):
            raise DriverError("WINDOW_NOT_FOUND", "the window is no longer the one you observed")
        step: dict[str, Any] = {"hwnd": win["hwnd"], "action": action, "route": args.get("route") or "background",
                                "mods": args.get("modifiers") or args.get("mods") or [],
                                "_expect_bounds": args.get("_expect_bounds")}
        for key in ("screen", "screen_from", "screen_to", "button", "count", "direction", "amount", "text", "keys",
                    "repeat", "path"):
            if key in args:
                step[key] = args[key]
        return step

    def dispatch(self, win: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
        data = self._run(self._request_step(win, action, args))
        return {"dispatched": bool(data.get("dispatched", True)), "action": action}

    def dispatch_batch(self, win: dict[str, Any], steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not steps:
            return []
        requests = [self._request_step(win, str(step["action"]), dict(step.get("args") or {})) for step in steps]
        data = self._run({"cmd": "actions", "steps": requests}, timeout=max(60.0, 10.0 + 3.0 * len(requests)))
        results: list[dict[str, Any]] = []
        for raw in _list(data.get("results")):
            if not isinstance(raw, dict):
                continue
            item: dict[str, Any] = {"ok": bool(raw.get("ok", False)), "action": str(raw.get("action") or "")}
            if raw.get("ms") is not None:
                item["ms"] = int(raw.get("ms") or 0)
            if item["ok"]:
                item["dispatched"] = bool(raw.get("dispatched", raw.get("action") == "wait"))
            else:
                item["code"] = str(raw.get("code") or "DRIVER_ERROR")
                item["message"] = str(raw.get("message") or "the action failed")
            results.append(item)
        return results

    def consent(self, app: dict[str, Any]) -> dict[str, Any]:
        data = self._run({"cmd": "consent", "app": str(app.get("app") or app.get("name") or ""),
                          "title": str(app.get("title") or app.get("window") or ""),
                          "session": str(app.get("session") or "")}, timeout=200.0)
        return {"choice": "allow" if data.get("choice") == "allow" else "deny",
                "allow_all": bool(data.get("allow_all", True)), "system_input": bool(data.get("system_input")),
                "remember": bool(data.get("remember"))}
