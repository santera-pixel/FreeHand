"""Add-ons: installed modules FreeHand wires into itself.

An add-on is a folder ``$FREEHAND_HOME/addons/<id>/`` with an ``addon.json`` manifest. An enabled add-on can
contribute a capability row to the session prompt, skills, MCP servers, lifecycle hooks, PATH shims, browser
assets, HTTP routes, workbench actions, limits readers, credential rows, session services and CLI commands.
Every path in a manifest is expanded when used: ``${addon}``, ``${freehand_home}``, ``${python}``,
``${pythonw}``, ``${node}`` and ``${env:NAME}``, so an add-on works from any checkout folder.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .runtime import auth, osutil

MANIFEST = "addon.json"
DISABLED = ".disabled"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
PLACEHOLDER = re.compile(r"\$\{([a-z_]+)(?::([^}]+))?\}")
WEB_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
             ".svg": "image/svg+xml", ".html": "text/html; charset=utf-8", ".json": "application/json",
             ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class AddonError(Exception):
    """A problem with one add-on that the person can fix, said in one line."""


class Addon:
    def __init__(self, root: Path, ident: str, manifest: dict[str, Any], enabled: bool) -> None:
        self.root = root
        self.id = ident
        self.manifest = manifest
        self.enabled = enabled

    @property
    def web(self) -> dict[str, Any]:
        raw = self.manifest.get("web")
        return raw if isinstance(raw, dict) else {}

    @property
    def python_path(self) -> Path | None:
        raw = self.manifest.get("python")
        if not isinstance(raw, str) or not raw.strip():
            return None
        path = Path(expand(raw.strip(), self.root))
        if not path.is_absolute():
            path = self.root / path
        return path if path.is_file() else None

    def card(self) -> dict[str, str]:
        m = self.manifest
        return {"name": " ".join(str(m.get("name") or self.id).split()),
                "kind": str(m.get("kind") or "module"),
                "description": " ".join(str(m.get("description") or "").split()),
                "call": " ".join(str(m.get("call") or "").split())}



def _no_window() -> dict[str, Any]:
    """No console window for a helper process on Windows (the platform's CREATE_NO_WINDOW)."""
    return {"creationflags": 0x08000000} if osutil.WINDOWS else {}

def _pythonw() -> str:
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe" if os.name == "nt" else "pythonw")
    return str(quiet if quiet.exists() else exe)


def expand(text: str, root: Path) -> str:
    mapping = {"addon": str(root), "freehand_home": str(auth.home()), "python": sys.executable,
               "pythonw": _pythonw(), "node": shutil.which("node") or "node"}

    def sub(m: re.Match[str]) -> str:
        key, arg = m.group(1), m.group(2)
        if key == "env":
            return os.environ.get(arg or "", "")
        return mapping.get(key, m.group(0))

    return PLACEHOLDER.sub(sub, text)


def expand_value(value: Any, root: Path) -> Any:
    if isinstance(value, str):
        return expand(value, root)
    if isinstance(value, list):
        return [expand_value(v, root) for v in value]
    if isinstance(value, dict):
        return {k: expand_value(v, root) for k, v in value.items()}
    return value


def addons_root() -> Path:
    return auth.home() / "addons"


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise AddonError(f"cannot read {path}: {exc.strerror or exc}") from None
    except ValueError as exc:
        raise AddonError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise AddonError(f"{path} must hold a JSON object")
    return data


def discover() -> list[Addon]:
    root = addons_root()
    out: list[Addon] = []
    if not root.is_dir():
        return out
    for folder in sorted(root.iterdir()):
        f = folder / MANIFEST
        if not folder.is_dir() or not f.is_file():
            continue
        try:
            manifest = _read_manifest(f)
        except AddonError:
            continue
        ident = str(manifest.get("id") or folder.name).strip()
        if not ID_RE.match(ident):
            continue
        out.append(Addon(folder, ident, manifest, not (folder / DISABLED).exists()))
    return out


def enabled_addons() -> list[Addon]:
    return [a for a in discover() if a.enabled]


# ---- what an enabled add-on contributes, read from manifests alone (no add-on code runs for these) ---------------- #

def cards() -> list[dict[str, str]]:
    return [a.card() for a in enabled_addons() if a.manifest.get("card") is not False]


def mcp_servers() -> dict[str, dict[str, Any]]:
    """MCP server specs declared by add-ons, paths and commands expanded. They replace a config.json server of the
    same name: the add-on carries the program, so an old path in config.json must not shadow it."""
    out: dict[str, dict[str, Any]] = {}
    for a in enabled_addons():
        raw = a.manifest.get("mcp")
        if not isinstance(raw, dict):
            continue
        for name, spec in raw.items():
            if not isinstance(spec, dict):
                continue
            spec = expand_value(spec, a.root)
            if not spec.get("description"):
                spec["description"] = str(a.manifest.get("description") or "")
            out[str(name)] = spec
    return out


def hooks(event: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for a in enabled_addons():
        raw = a.manifest.get("hooks")
        if not isinstance(raw, dict):
            continue
        entries = raw.get(event)
        if isinstance(entries, (str, dict)):
            entries = [entries]
        if not isinstance(entries, list):
            continue
        for item in entries:
            if isinstance(item, str):
                item = {"command": item}
            if not isinstance(item, dict) or not str(item.get("command") or "").strip():
                continue
            try:
                timeout = max(1.0, min(float(item.get("timeout_s", 15)), 120.0))
            except (TypeError, ValueError):
                timeout = 15.0
            out.append({"command": expand(str(item["command"]).strip(), a.root), "timeout_s": timeout})
    return out


def skill_dirs() -> list[Path]:
    out: list[Path] = []
    for a in enabled_addons():
        raw = a.manifest.get("skills")
        if raw is None and (a.root / "skills").is_dir():
            raw = ["skills"]
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            continue
        for rel in raw:
            folder = (a.root / expand(str(rel), a.root)).resolve()
            if folder.is_dir() and folder not in out:
                out.append(folder)
    return out


def session_services() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for a in enabled_addons():
        raw = a.manifest.get("session_services")
        if isinstance(raw, dict):
            for name, spec in raw.items():
                if isinstance(spec, dict):
                    out[str(name)] = spec
    return out


def apply_session_services(services: dict[str, Any]) -> None:
    for name, spec in session_services().items():
        services[name] = spec


def service_labels() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for a in enabled_addons():
        raw = a.manifest.get("service_labels")
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and item.get("contains") and item.get("label"):
                    out.append((str(item["contains"]), str(item["label"])))
    return out


# ---- Python add-ons: addon.py with register(api) ---------------------------------------------------------------- #

class Api:
    """What an add-on's ``register(api)`` receives; each call adds one contribution to the process-wide registry."""

    def __init__(self, registry: "Registry", addon: Addon) -> None:
        self._registry = registry
        self._addon = addon

    def route(self, method: str, pattern: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        """An HTTP route under /api/...: handler(ctx) returns JSON-able data. ``<name>`` captures one path segment."""
        self._registry.routes.append({"method": method.upper(), "pattern": pattern, "regex": _compile(pattern),
                                      "handler": handler, "addon": self._addon.id})

    def workbench_action(self, name: str, fn: Callable[[dict[str, Any]], Any]) -> None:
        """GET or POST /api/workbench/<name>: fn(data) returns the JSON body."""
        self._registry.workbench_actions[name] = fn

    def limits_reader(self, service: str, fn: Callable[[], dict[str, Any]]) -> None:
        self._registry.limit_readers[service] = fn

    def credentials(self, fn: Callable[[], list[dict[str, Any]]]) -> None:
        """fn() adds credential rows to the service list."""
        self._registry.credential_providers.append(fn)

    def cli(self, name: str, help_text: str, fn: Callable[[list[str]], int]) -> None:
        """A ``freehand <name> ...`` command: fn(argv) returns the exit code."""
        self._registry.cli_commands[name] = (help_text, fn)

    def capability_line(self, fn: Callable[[], str | None]) -> None:
        """fn() returns one extra line for the session's <capabilities> block, or None."""
        self._registry.capability_fns.append(fn)

    def csp(self, kind: str, source: str) -> None:
        if kind in ("connect", "frame") and source:
            self._registry.csp[kind].append(source)


def _compile(pattern: str) -> re.Pattern[str]:
    parts: list[str] = []
    for piece in re.split(r"(<[A-Za-z_][A-Za-z0-9_]*>)", pattern):
        if piece.startswith("<") and piece.endswith(">"):
            parts.append(f"(?P<{piece[1:-1]}>[^/]+)")
        else:
            parts.append(re.escape(piece))
    return re.compile("^" + "".join(parts) + "$")


class Registry:
    def __init__(self, addons: list[Addon] | None = None) -> None:
        self.addons = discover() if addons is None else addons
        self.errors: dict[str, str] = {}
        self.routes: list[dict[str, Any]] = []
        self.workbench_actions: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self.limit_readers: dict[str, Callable[[], dict[str, Any]]] = {}
        self.credential_providers: list[Callable[[], list[dict[str, Any]]]] = []
        self.cli_commands: dict[str, tuple[str, Callable[[list[str]], int]]] = {}
        self.capability_fns: list[Callable[[], str | None]] = []
        self.csp: dict[str, list[str]] = {"connect": [], "frame": []}
        for a in self.addons:
            if not a.enabled:
                continue
            for kind in ("connect", "frame"):
                for source in a.web.get(kind) or []:
                    if isinstance(source, str) and source:
                        self.csp[kind].append(expand(source, a.root))
            raw_python = a.manifest.get("python")
            if isinstance(raw_python, str) and raw_python.strip():
                if a.python_path is None:
                    self.errors[a.id] = f"python entry not found: {raw_python}"
                else:
                    self._load(a)

    def _load(self, addon: Addon) -> None:
        name = "freehand_addon_" + re.sub(r"\W", "_", addon.id)
        try:
            spec = importlib.util.spec_from_file_location(name, addon.python_path)
            if spec is None or spec.loader is None:
                raise ImportError("not a Python module")
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            saved = list(sys.path)
            sys.path.insert(0, str(addon.root))
            try:
                spec.loader.exec_module(module)
                register = getattr(module, "register", None)
                if callable(register):
                    register(Api(self, addon))
            finally:
                sys.path[:] = saved
        except Exception as exc:  # noqa: BLE001 - one broken add-on must not stop the others
            self.errors[addon.id] = f"{type(exc).__name__}: {exc}"

    def match_route(self, method: str, path: str) -> tuple[Callable[[dict[str, Any]], Any], dict[str, str]] | None:
        for r in self.routes:
            if r["method"] != method:
                continue
            hit = r["regex"].match(path)
            if hit:
                return r["handler"], hit.groupdict()
        return None

    def extra_credentials(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for fn in self.credential_providers:
            try:
                found = fn()
            except Exception:  # noqa: BLE001 - a credential row is never worth failing a page for
                continue
            if isinstance(found, list):
                rows.extend(r for r in found if isinstance(r, dict))
        return rows

    def csp_sources(self) -> dict[str, list[str]]:
        return {k: list(dict.fromkeys(v)) for k, v in self.csp.items()}


_registry: Registry | None = None


def registry() -> Registry:
    global _registry
    if _registry is None:
        _registry = Registry()
    return _registry


def reload() -> Registry:
    global _registry
    _registry = None
    return registry()


def workbench_action(name: str) -> Callable[[dict[str, Any]], Any] | None:
    return registry().workbench_actions.get(name)


def limits_reader(service: str) -> Callable[[], dict[str, Any]] | None:
    return registry().limit_readers.get(service)


def extra_credentials() -> list[dict[str, Any]]:
    return registry().extra_credentials()


def csp_sources() -> dict[str, list[str]]:
    return registry().csp_sources()


def capability_lines() -> list[str]:
    out: list[str] = []
    for fn in registry().capability_fns:
        try:
            line = fn()
        except Exception:  # noqa: BLE001 - the prompt must still be written when an add-on's line fails
            continue
        if line:
            out.append(str(line))
    return out


def add_cli(sub: Any) -> None:
    for name, (help_text, fn) in registry().cli_commands.items():
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("args", nargs=argparse.REMAINDER, help=f"run `freehand {name} help` for usage")
        parser.set_defaults(func=lambda ns, fn=fn: fn(list(ns.args or [])))


# ---- browser assets ---------------------------------------------------------------------------------------------- #

def _asset_url(addon: Addon, rel: str) -> str:
    return f"/addons/{addon.id}/{str(rel).replace(os.sep, '/').lstrip('/')}"


def inject_index(page: bytes) -> bytes:
    styles: list[str] = []
    scripts: list[str] = []
    for a in enabled_addons():
        web = a.web
        for rel in web.get("styles") or []:
            if isinstance(rel, str) and rel.strip():
                styles.append(f'<link rel="stylesheet" href="{_asset_url(a, rel.strip())}">')
        for rel in web.get("scripts") or []:
            if isinstance(rel, str) and rel.strip():
                scripts.append(f'<script src="{_asset_url(a, rel.strip())}"></script>')
    if not styles and not scripts:
        return page
    text = page.decode("utf-8", "replace")
    if styles and "</head>" in text:
        text = text.replace("</head>", "\n".join(styles) + "\n</head>", 1)
    if scripts and "</body>" in text:
        text = text.replace("</body>", '<script src="/addons-api.js"></script>\n' + "\n".join(scripts) + "\n</body>", 1)
    return text.encode("utf-8")


def static(path: str) -> tuple[bytes, str] | None:
    """A file from an enabled add-on's web/ folder, addressed as /addons/<id>/<relative path>."""
    parts = path.split("/", 3)
    if len(parts) != 4 or parts[1] != "addons":
        return None
    a = next((x for x in enabled_addons() if x.id == parts[2]), None)
    if a is None:
        return None
    base = (a.root / "web").resolve()
    target = (base / parts[3]).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if not target.is_file():
        return None
    return target.read_bytes(), WEB_TYPES.get(target.suffix.lower(), "application/octet-stream")


# ---- PATH shims -------------------------------------------------------------------------------------------------- #

def bin_dir() -> Path:
    return auth.home() / "bin"


def _bin_commands(addon: Addon) -> dict[str, list[str]]:
    raw = addon.manifest.get("bin")
    out: dict[str, list[str]] = {}
    if not isinstance(raw, dict):
        return out
    for name, argv in raw.items():
        if isinstance(argv, str):
            argv = [argv]
        if isinstance(argv, list) and argv and ID_RE.match(str(name)):
            out[str(name)] = [expand(str(x), addon.root) for x in argv]
    return out


def _cmd_shim(argv: list[str]) -> str:
    line = " ".join(f'"{a}"' for a in argv)
    return f"@rem freehand-addon-shim\r\n@echo off\r\n{line} %*\r\n"


def _sh_shim(argv: list[str]) -> str:
    quoted = []
    for a in argv:
        posix = a.replace("\\", "/")
        quoted.append("'" + posix.replace("'", "'\''") + "'")
    return "# freehand-addon-shim\n#!/usr/bin/env sh\nexec " + " ".join(quoted) + ' "$@"\n'


def write_shims() -> list[Path]:
    folder = bin_dir()
    folder.mkdir(parents=True, exist_ok=True)
    wanted: dict[str, list[str]] = {}
    for a in enabled_addons():
        wanted.update(_bin_commands(a))
    for f in folder.iterdir():
        if f.is_file() and f.suffix in (".cmd", ""):
            try:
                head = f.read_text(encoding="utf-8", errors="replace")[:200]
            except OSError:
                continue
            if "freehand-addon-shim" in head and f.stem not in wanted:
                f.unlink(missing_ok=True)
    made: list[Path] = []
    for name, argv in wanted.items():
        (folder / f"{name}.cmd").write_bytes(_cmd_shim(argv).encode("utf-8"))
        shim = folder / name
        shim.write_bytes(_sh_shim(argv).encode("utf-8"))
        try:
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
        except OSError:
            pass
        made += [folder / f"{name}.cmd", shim]
    return made


def path_install() -> str:
    """Add the shim folder to this user's PATH. Windows writes the user environment; elsewhere it prints the line."""
    folder = str(bin_dir())
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            try:
                current, kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current, kind = "", winreg.REG_EXPAND_SZ
            parts = [p for p in str(current).split(";") if p]
            if any(os.path.normcase(os.path.normpath(p)) == os.path.normcase(os.path.normpath(folder)) for p in parts):
                return f"{folder} is already on PATH"
            parts.append(folder)
            winreg.SetValueEx(key, "Path", 0, kind or winreg.REG_EXPAND_SZ, ";".join(parts))
        return f"added {folder} to PATH; open a new terminal"
    return f'export PATH="$HOME/.freehand/bin:$PATH"   # add this to your shell profile ({folder})'


# ---- install, remove, enable, disable, update -------------------------------------------------------------------- #

def _ident(manifest: dict[str, Any], fallback: str) -> str:
    ident = str(manifest.get("id") or fallback).strip()
    if not ID_RE.match(ident):
        raise AddonError(f"addon id {ident!r} must match {ID_RE.pattern}")
    return ident


def _find(ident: str) -> Addon:
    for a in discover():
        if a.id == ident:
            return a
    raise AddonError(f"no add-on named {ident}")


def install(source: str) -> Addon:
    root = addons_root()
    root.mkdir(parents=True, exist_ok=True)
    src = Path(source).expanduser()
    if src.is_dir():
        manifest = _read_manifest(src / MANIFEST)
        ident = _ident(manifest, src.name)
        target = root / ident
        if target.exists():
            raise AddonError(f"{ident} is already installed; update it or remove it first")
        shutil.copytree(src, target, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"))
    else:
        if not re.match(r"^(https?://|git@|ssh://|file://)", source) and not source.endswith(".git"):
            raise AddonError("Give a git URL (https://… or git@…) or a local folder that holds addon.json.")
        tmp = root / f".install-{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            proc = subprocess.run(["git", "clone", "--depth", "1", source, str(tmp)], capture_output=True,
                                  text=True, **_no_window())
            if proc.returncode != 0:
                raise AddonError((proc.stderr or proc.stdout or "git clone failed").strip()[-400:])
            manifest = _read_manifest(tmp / MANIFEST)
            ident = _ident(manifest, "addon")
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        target = root / ident
        if target.exists():
            shutil.rmtree(tmp, ignore_errors=True)
            raise AddonError(f"{ident} is already installed; update it or remove it first")
        tmp.rename(target)
    reload()
    write_shims()
    return _find(ident)


def remove(ident: str) -> str:
    addon = _find(ident)
    shutil.rmtree(addon.root)
    reload()
    write_shims()
    return ident


def set_enabled(ident: str, enabled: bool) -> None:
    addon = _find(ident)
    marker = addon.root / DISABLED
    if enabled:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text("disabled\n", encoding="utf-8")
    reload()
    write_shims()


def update(ident: str | None = None) -> list[tuple[str, str]]:
    targets = [_find(ident)] if ident else enabled_addons()
    results: list[tuple[str, str]] = []
    for a in targets:
        if not (a.root / ".git").exists():
            results.append((a.id, "not a git checkout; reinstall it from its repository to update"))
            continue
        proc = subprocess.run(["git", "-C", str(a.root), "pull", "--ff-only"], capture_output=True, text=True,
                              **_no_window())
        said = (proc.stdout or proc.stderr or "").strip().splitlines()
        results.append((a.id, said[-1] if said else ("updated" if proc.returncode == 0 else "git pull failed")))
    reload()
    write_shims()
    return results


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=0.4):
            return True
    except OSError:
        return False


def service_spec(addon: Addon) -> dict[str, Any] | None:
    raw = addon.manifest.get("service")
    return raw if isinstance(raw, dict) and raw.get("start") else None


def start_service(ident: str, wait_s: float = 4.0) -> str:
    addon = _find(ident)
    spec = service_spec(addon)
    if spec is None:
        raise AddonError(f"{ident} has no service in its manifest")
    port = int(spec.get("port") or 0)
    if port and _port_open(port):
        return f"{ident} is already listening on 127.0.0.1:{port}"
    argv = [expand(str(x), addon.root) for x in spec["start"]]
    try:
        osutil.popen_detached(argv, cwd=str(addon.root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise AddonError(f"could not start {ident}: {exc}") from None
    if port:
        deadline = time.time() + wait_s
        while time.time() < deadline:
            if _port_open(port):
                return f"{ident} listening on 127.0.0.1:{port}"
            time.sleep(0.2)
        return f"{ident} started; 127.0.0.1:{port} is not answering yet"
    return f"{ident} started"


# ---- `freehand addons` and `freehand addons doctor` -------------------------------------------------------------- #

def _problems(addon: Addon, reg: Registry) -> list[str]:
    out: list[str] = []
    if addon.id in reg.errors:
        out.append(f"addon.py failed: {reg.errors[addon.id]}")
    req = addon.manifest.get("requires")
    if isinstance(req, dict):
        for cmd in req.get("commands") or []:
            if not shutil.which(str(cmd)):
                out.append(f"command not found: {cmd}")
        for name in req.get("env") or []:
            if not os.environ.get(str(name)):
                out.append(f"environment variable not set: {name}")
        for mod in req.get("python") or []:
            if importlib.util.find_spec(str(mod)) is None:
                out.append(f"Python package not installed: {mod}")
    for rel in addon.web.get("scripts") or []:
        if not (addon.root / "web" / str(rel)).is_file():
            out.append(f"web script missing: web/{rel}")
    for rel in addon.web.get("styles") or []:
        if not (addon.root / "web" / str(rel)).is_file():
            out.append(f"web style missing: web/{rel}")
    return out


def cli_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="freehand addons",
                                     description="Add-ons: install, remove, enable, disable, update, check.")
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("list", help="installed add-ons and what each contributes")
    p = sub.add_parser("install", help="install from a git URL or a local folder that holds addon.json")
    p.add_argument("source")
    for name, help_text in (("remove", "delete an add-on from this machine"), ("enable", "turn an add-on on"),
                            ("disable", "turn an add-on off without deleting it"),
                            ("up", "start an add-on's local service")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("id")
    p = sub.add_parser("update", help="git pull every add-on (or one), then rewrite its shims")
    p.add_argument("id", nargs="?")
    p = sub.add_parser("doctor", help="check every enabled add-on's requirements and files")
    p.add_argument("id", nargs="?")
    p = sub.add_parser("env", help="where the CLI shims live, and how to put that folder on PATH")
    p.add_argument("--install", action="store_true", help="add the shim folder to this user's PATH")
    args = parser.parse_args(argv)
    action = args.action or "list"
    try:
        if action == "list":
            return _cmd_list()
        if action == "install":
            a = install(args.source)
            print(f"installed {a.id} {a.manifest.get('version') or ''}".rstrip() + f"  ({a.root})")
            print("Restart FreeHand to load it. Check it with: freehand addons doctor " + a.id)
            return 0
        if action == "remove":
            print(f"removed {remove(args.id)}")
            return 0
        if action == "enable":
            set_enabled(args.id, True)
            print(f"enabled {args.id}")
            return 0
        if action == "disable":
            set_enabled(args.id, False)
            print(f"disabled {args.id}")
            return 0
        if action == "update":
            for ident, line in update(args.id):
                print(f"{ident}: {line}")
            return 0
        if action == "up":
            print(start_service(args.id))
            return 0
        if action == "doctor":
            return _cmd_doctor(args.id)
        if action == "env":
            if args.install:
                print(path_install())
            print(f"shims: {bin_dir()}")
            print(f'bash:  export PATH="{bin_dir()}:$PATH"')
            print(f'cmd:   set PATH=%PATH%;{bin_dir()}')
            return 0
    except AddonError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    parser.print_help()
    return 0


def _cmd_list() -> int:
    reg = registry()
    addons = reg.addons
    if not addons:
        print("No add-ons installed. Install one: freehand addons install <git-url>")
        return 0
    for a in addons:
        state_text = "enabled" if a.enabled else "disabled"
        print(f"{a.id} {a.manifest.get('version') or ''}  [{state_text}]  {a.card()['description']}")
        print(f"    {a.root}")
        if a.id in reg.errors:
            print(f"    problem: {reg.errors[a.id]}")
    return 0


def _cmd_doctor(ident: str | None) -> int:
    reg = registry()
    targets = [_find(ident)] if ident else [a for a in reg.addons if a.enabled]
    bad = 0
    for a in targets:
        problems = _problems(a, reg)
        if problems:
            bad += 1
            print(f"{a.id}: {len(problems)} problem(s)")
            for line in problems:
                print(f"  - {line}")
        else:
            print(f"{a.id}: ok")
    if not targets:
        print("No enabled add-ons.")
    return 1 if bad else 0
