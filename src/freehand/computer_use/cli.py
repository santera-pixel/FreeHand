"""`freehand cua` (model-facing, bash-invoked) and `freehand computer-use` (person-facing setup)."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import service, state
from .drivers import DriverError, load_driver
from .service import CuaError

HELP = """Computer Use (bash-invoked): observe a granted desktop window, then run UI actions.

  freehand cua help                 this text; `help api` for the action schema
  freehand cua doctor               driver, session, skill and policy status
  freehand cua apps                 running apps (app_ref, name, pid, windows, granted)
  freehand cua windows --app APP    windows of an app (win_ref, title, bounds, foreground)
  freehand cua see --app APP --window WIN [--ax] [--zoom X,Y,W,H] [--no-attach] [--text-only]
                                    capture + attach a screenshot; prints obs_...; --ax reads the UI tree
  freehand cua run --obs OBS -      read a JSON array of actions from stdin (or a file); stop on first error;
                                    ends with an observation unless --no-observe
  freehand cua status | release | stop

First use of a new app fails with APP_NOT_GRANTED: ask the person to run `freehand computer-use allow APP`.
Default input route is background; system mouse/keyboard requires the person to enable it.
"""

API_HELP = """Action API (JSON array, executed in order; first error stops the run):

  {"click": [x, y]}                         pixel in the latest screenshot (add "space":"relative" for 0-999)
        optional object form: {"x":..,"y":..,"button":"left|right|middle","count":1,"modifiers":["ctrl"],
                               "route":"background|system","space":"pixels|relative"}
  {"double_click": [x, y]}  {"right_click": [x, y]}  {"middle_click": [x, y]}
  {"move": [x, y]}                          pointer move (system route)
  {"drag": [[x1, y1], [x2, y2]]}            drag (system route)
  {"scroll": {"direction":"down","amount":3,"at":[x, y]}}    at is optional; default image centre
  {"type": "literal text"}                  background posts WM_CHAR; "route":"system" uses Unicode input
  {"key": "ctrl+s"}                         key or combination; optional {"keys":"ctrl+s","repeat":2}
  {"paste": "text"}                         same input path as type; never reads the clipboard
  {"invoke": "e11"}                         default action on an element from the same observation's --ax tree
  {"set_value": {"id": "e14", "text": "..."}}   set a ValuePattern control
  {"activate": {}}                          bring the window to the foreground
  {"wait": 300}                             pause, 0-10000 ms
  {"observe": {"attach": true, "ax": false, "zoom": [x, y, w, h]}}   new observation; old coordinates/ids expire

Coordinates are pixels in the observation image printed by `freehand cua see` (or the crop for --zoom).
Every run ends with an observation automatically unless --no-observe is passed; an explicit observe step in the
middle of a batch refreshes coordinates and element ids. Consecutive direct actions run in one helper call.
"""


def _fail(exc: Exception) -> int:
    if isinstance(exc, (CuaError, DriverError)):
        print(exc.code + ": " + exc.message, file=sys.stderr)
    else:
        print("ERROR: " + str(exc), file=sys.stderr)
    return 1


def _driver_or_error():
    try:
        return load_driver()
    except DriverError as exc:
        raise CuaError(exc.code, exc.message) from None


def _driver_info() -> tuple[str, bool]:
    try:
        drv = load_driver()
        info = drv.info()
        return str(info.get("name", "driver")) + (" (" + str(info.get("detail")) + ")" if info.get("detail") else ""), bool(info.get("available", True))
    except DriverError as exc:
        return "unavailable: " + exc.message, False


def cmd_apps(args: argparse.Namespace) -> int:
    cfg = service.require_enabled()
    drv = _driver_or_error()
    apps = drv.list_apps()
    if args.json:
        print(json.dumps({"apps": apps, "grants": cfg.get("grants", [])}, ensure_ascii=False))
        return 0
    if not apps:
        print("No visible application windows found.")
        return 0
    for app in apps:
        granted = "yes" if state.is_granted(cfg, app) else "no"
        print(str(app["app_ref"]) + "  " + str(app.get("name", ""))[:40] + "  pid=" + str(app.get("pid", "?"))
              + "  windows=" + str(app.get("windows", 0)) + "  granted=" + granted)
    return 0


def cmd_windows(args: argparse.Namespace) -> int:
    service.require_enabled()
    drv = _driver_or_error()
    windows = drv.list_windows(args.app)
    if not windows:
        raise CuaError("APP_NOT_FOUND", "no running app matches " + args.app + "; run `freehand cua apps`")
    for w in windows:
        b = w.get("bounds") or [0, 0, 0, 0]
        state_bits = []
        if w.get("minimized"):
            state_bits.append("minimized")
        if w.get("foreground"):
            state_bits.append("foreground=yes")
        print(str(w["win_ref"]) + "  " + repr(str(w.get("title", ""))[:70]) + "  " + str(int(b[2]) - int(b[0]))
              + "x" + str(int(b[3]) - int(b[1])) + ("  " + " ".join(state_bits) if state_bits else ""))
    return 0


def cmd_see(args: argparse.Namespace) -> int:
    cfg = service.require_enabled()
    drv = _driver_or_error()
    win = service.resolve_window(drv, cfg, args.app, args.window)
    zoom = service.parse_zoom(args.zoom)
    rec, note = service.do_observe(drv, win, cfg, ax=bool(args.ax), zoom=zoom, attach=not args.no_attach,
                                   text_only=bool(args.text_only))
    if args.json:
        out = {k: rec.get(k) for k in ("obs_id", "app_ref", "win_ref", "title", "image_size", "crop", "bounds",
                                       "foreground", "attached")}
        out["attach"] = note
        out["elements"] = rec.get("elements", {}) if (args.ax or args.text_only) else {}
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("\n".join(service.summary_lines(rec, note, ax=bool(args.ax or args.text_only))))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    service.require_enabled()
    source = args.source
    if source in ("-", ""):
        if sys.stdin.isatty():
            raise CuaError("INVALID_ARGUMENT", "read the actions from stdin: freehand cua run --obs OBS - <<'JSON' ... JSON")
        raw = sys.stdin.read()
    else:
        raw = Path(source).read_text(encoding="utf-8")
    try:
        actions = json.loads(raw)
    except ValueError as exc:
        raise CuaError("INVALID_ARGUMENT", "actions are not valid JSON: " + str(exc)) from None
    rc, lines = service.run_actions(args.obs, actions, attach=not args.no_attach, text_only=bool(args.text_only),
                                    auto_observe=not args.no_observe)
    if args.json:
        print(json.dumps({"ok": rc == 0, "lines": lines}, ensure_ascii=False))
    else:
        print("\n".join(lines))
    return rc


def _status_text() -> str:
    cfg = state.load_config()
    info, available = _driver_info()
    lease = state.get_lease(cfg)
    skill = "installed" if state.skill_path().is_file() else "not installed"
    left = ("; expires in " + str(max(0, int(float(lease["expires_at"]) - time.time()))) + "s") if lease else ""
    lease_text = ("owner=" + str(lease.get("owner")) + left) if lease else "none"
    home = state.session_home()
    lines = ["computer use: " + ("enabled" if cfg.get("enabled") else "disabled"),
             "driver: " + info + ("" if available else ""),
             "system input: " + ("on" if cfg.get("system_input") else "off"),
             "grants: " + str(len(cfg.get("grants", []))),
             "lease: " + lease_text,
             "skill: " + skill,
             "session: " + (str(home) if home else "none (FREEHAND_SESSION is not set)")]
    return "\n".join(lines)


def cmd_status(args: argparse.Namespace) -> int:
    print(_status_text())
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    if state.release_lease():
        print("desktop lease released")
        return 0
    lease = state.get_lease()
    raise CuaError("DESKTOP_LEASED_BY", "the lease belongs to another session: " + str((lease or {}).get("owner")))


def cmd_stop(args: argparse.Namespace) -> int:
    owner = (state.get_lease() or {}).get("owner")
    if owner not in (None, state.owner()) and not state.release_lease():
        raise CuaError("DESKTOP_LEASED_BY", "the lease belongs to another session: " + str(owner))
    state.release_lease()
    print("no run is in flight; desktop lease released")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    print(_status_text())
    cfg = state.load_config()
    if not cfg.get("enabled"):
        print("note: Computer Use is disabled; the person can enable it with `freehand computer-use enable`.")
    info, available = _driver_info()
    return 0 if available else 1


# ---- person-facing setup --------------------------------------------------------------------------------------- #
def _require_tty() -> None:
    if not sys.stdin.isatty():
        raise CuaError("TTY_REQUIRED", "this setup command must be run by the person in an interactive terminal")


def _find_app(drv: Any, app_ref: str) -> dict[str, Any]:
    for app in drv.list_apps():
        if app.get("app_ref") == app_ref:
            return app
    raise CuaError("APP_NOT_FOUND", "no running app has app_ref " + app_ref + "; run `freehand computer-use apps`")


def cmd_admin_enable(args: argparse.Namespace) -> int:
    _require_tty()
    cfg, note = state.set_enabled(True, system_input=True if args.system_input else None)
    print("Computer Use enabled" + (" with system mouse/keyboard input allowed" if cfg.get("system_input") else
                                     " (background input only)"))
    print(note)
    info, available = _driver_info()
    print("driver: " + info)
    if not available:
        print("warning: no driver is available here; `freehand cua doctor` shows why.", file=sys.stderr)
    return 0


def cmd_admin_disable(args: argparse.Namespace) -> int:
    _require_tty()
    _cfg, note = state.set_enabled(False)
    state.release_lease(force=True)
    print("Computer Use disabled; " + note)
    return 0


def cmd_admin_allow(args: argparse.Namespace) -> int:
    _require_tty()
    drv = _driver_or_error()
    app = _find_app(drv, args.app)
    state.grant_app(app)
    print("allowed " + str(app.get("name", "")) + " (" + str(app.get("identity", "")) + ") for Computer Use")
    return 0


def cmd_admin_revoke(args: argparse.Namespace) -> int:
    _require_tty()
    removed = state.revoke_grant(args.key)
    print("revoked " + str(removed) + " grant(s)")
    return 0 if removed else 1


def cmd_admin_grants(args: argparse.Namespace) -> int:
    grants = state.load_config().get("grants", [])
    if not grants:
        print("No saved app grants.")
        return 0
    for g in grants:
        print(str(g.get("app_ref", "")) + "  " + str(g.get("name", "")) + "  " + str(g.get("identity", "")))
    return 0


def cmd_admin_apps(args: argparse.Namespace) -> int:
    drv = _driver_or_error()
    for app in drv.list_apps():
        print(str(app.get("app_ref", "")) + "  " + str(app.get("name", "")) + "  pid=" + str(app.get("pid", "?"))
              + "  " + str(app.get("identity", "")))
    return 0


def _cua_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="freehand cua", add_help=False)
    sub = parser.add_subparsers(dest="cua_command")
    p = sub.add_parser("apps"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_apps)
    p = sub.add_parser("windows"); p.add_argument("--app", required=True); p.set_defaults(func=cmd_windows)
    p = sub.add_parser("see")
    p.add_argument("--app", required=True); p.add_argument("--window", required=True)
    p.add_argument("--ax", action="store_true"); p.add_argument("--zoom")
    p.add_argument("--no-attach", action="store_true"); p.add_argument("--text-only", action="store_true")
    p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_see)
    p = sub.add_parser("run")
    p.add_argument("--obs", required=True); p.add_argument("source", nargs="?", default="-")
    p.add_argument("--no-attach", action="store_true"); p.add_argument("--no-observe", action="store_true")
    p.add_argument("--text-only", action="store_true")
    p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_run)
    for name, func in (("status", cmd_status), ("release", cmd_release), ("stop", cmd_stop), ("doctor", cmd_doctor)):
        sub.add_parser(name).set_defaults(func=func)
    return parser


def _admin_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="freehand computer-use", add_help=False)
    sub = parser.add_subparsers(dest="admin_command")
    p = sub.add_parser("enable"); p.add_argument("--system-input", action="store_true"); p.set_defaults(func=cmd_admin_enable)
    p = sub.add_parser("disable"); p.set_defaults(func=cmd_admin_disable)
    p = sub.add_parser("allow"); p.add_argument("app"); p.set_defaults(func=cmd_admin_allow)
    p = sub.add_parser("revoke"); p.add_argument("key"); p.set_defaults(func=cmd_admin_revoke)
    p = sub.add_parser("grants"); p.set_defaults(func=cmd_admin_grants)
    p = sub.add_parser("apps"); p.set_defaults(func=cmd_admin_apps)
    p = sub.add_parser("status"); p.set_defaults(func=cmd_status)
    p = sub.add_parser("doctor"); p.set_defaults(func=cmd_doctor)
    return parser


ADMIN_HELP = """Computer Use setup (person-facing; enable/disable/allow/revoke require an interactive terminal):

  freehand computer-use enable [--system-input]   enable Computer Use (off by default)
  freehand computer-use disable                   disable it, remove its bundled skill, release the lease
  freehand computer-use apps                      list running apps with their app_ref
  freehand computer-use allow APP_REF             save an app grant after reviewing it
  freehand computer-use revoke APP_REF|IDENTITY   remove a saved grant
  freehand computer-use grants                    list saved grants
  freehand computer-use status | doctor
"""


def cua_main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(API_HELP if len(argv) > 1 and argv[1] == "api" else HELP)
        return 0
    parser = _cua_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if not getattr(args, "func", None):
        print(HELP)
        return 0
    try:
        return int(args.func(args) or 0)
    except (CuaError, DriverError) as exc:
        return _fail(exc)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - keep CLI output short for the model
        return _fail(exc)


def admin_main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(ADMIN_HELP)
        return 0
    parser = _admin_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if not getattr(args, "func", None):
        print(ADMIN_HELP)
        return 0
    try:
        return int(args.func(args) or 0)
    except (CuaError, DriverError) as exc:
        return _fail(exc)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
