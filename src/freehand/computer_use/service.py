"""Computer Use operations: observe a window, run an action batch, keep observations and the ledger."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import state
from .drivers import DriverError, load_driver


class CuaError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


POINT_ACTIONS = {"click", "double_click", "right_click", "middle_click", "move", "drag", "scroll"}
TEXT_ACTIONS = {"type", "paste"}
SYSTEM_ACTIONS = POINT_ACTIONS | TEXT_ACTIONS | {"key"}


def require_enabled(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or state.load_config()
    if not cfg.get("enabled"):
        raise CuaError("CUA_DISABLED", "Computer Use is off. Ask the person to enable it with `freehand computer-use enable`.")
    return cfg


def shot_path(win_ref: str, zoom: bool = False) -> Path:
    home = state.session_home()
    folder = (home / "cua") if home else (state.root() / "shots")
    folder.mkdir(parents=True, exist_ok=True)
    suffix = "-zoom" if zoom else ""
    return folder / ("cua-screenshot-" + win_ref + suffix + ".png")


def attach_image(path: Path) -> tuple[bool, str]:
    """Attach a screenshot through FreeHand's existing see implementation."""
    home = state.session_home()
    if home is None:
        return False, "not attached (no FREEHAND_SESSION); screenshot: " + str(path)
    try:
        from freehand import inputs, session
        limit = int(session.load_settings().get("image_max_bytes") or 4_000_000)
        text, ok = inputs.attach_seen_images(home / "transcript.json", [str(path)], cwd=Path.cwd(),
                                             max_bytes=limit)
        return ok, text
    except Exception as exc:  # noqa: BLE001 - the bridge reports a model-readable failure
        return False, "SEE_BRIDGE_UNAVAILABLE: " + str(exc)


def resolve_window(drv: Any, cfg: dict[str, Any], app_ref: str, win_ref: str) -> dict[str, Any]:
    windows = drv.list_windows(app_ref)
    if not windows:
        raise CuaError("APP_NOT_FOUND", "no running app matches " + app_ref + "; run `freehand cua apps`")
    win = next((w for w in windows if w.get("win_ref") == win_ref), None)
    if win is None:
        raise CuaError("WINDOW_NOT_FOUND", "no window " + win_ref + " in " + app_ref + "; run `freehand cua windows --app " + app_ref + "`")
    ensure_allowed(drv, cfg, win)
    return win


def ensure_allowed(drv: Any, cfg: dict[str, Any], app: dict[str, Any]) -> None:
    """Saved grant, live task approval, or one native task dialog on first use."""
    if state.is_allowed(cfg, app):
        return
    info = dict(app)
    info["session"] = state.owner()
    decision: Any = None
    try:
        if hasattr(drv, "consent"):
            decision = drv.consent(info)
    except DriverError as exc:
        raise CuaError(exc.code, exc.message) from None
    if isinstance(decision, dict) and decision.get("choice") == "allow":
        allow_all = bool(decision.get("allow_all", True))
        system_input = bool(decision.get("system_input", False))
        remember = bool(decision.get("remember", False))
        state.grant_session(app, allow_all=allow_all, system_input=system_input, remember=remember)
        state.log_event("consent", app=app.get("app_ref", ""), identity=str(app.get("identity", "")),
                        allow_all=allow_all, system_input=system_input, remember=remember, scope="task")
        return
    ref = str(app.get("app_ref") or "")
    raise CuaError("APP_NOT_GRANTED", ref + " (" + str(app.get("app") or "") + ") is not approved. "
                   "Ask the person to approve it in the Computer Use dialog, or run: freehand computer-use allow " + ref)


def parse_zoom(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    try:
        parts = [int(float(p.strip())) for p in raw.split(",")]
    except ValueError:
        raise CuaError("INVALID_ARGUMENT", "--zoom takes X,Y,W,H in screenshot pixels") from None
    if len(parts) != 4 or parts[0] < 0 or parts[1] < 0 or parts[2] <= 0 or parts[3] <= 0:
        raise CuaError("INVALID_ARGUMENT", "--zoom takes X,Y,W,H with non-negative X,Y and positive W,H")
    return parts


def _record_from(drv_result: dict[str, Any], win: dict[str, Any], zoom: list[int] | None, ax: bool) -> dict[str, Any]:
    elements: dict[str, Any] = {}
    shown: list[dict[str, Any]] = []
    for i, el in enumerate(drv_result.get("ax") or [], 1):
        eid = "e" + str(i)
        item = {"id": eid, "role": el.get("role", ""), "name": el.get("name", ""), "value": el.get("value", ""),
                "enabled": bool(el.get("enabled", True)), "bounds": el.get("bounds"), "path": el.get("path", []),
                "patterns": el.get("patterns", [])}
        elements[eid] = item
        shown.append(item)
    fresh = drv_result.get("window") or win
    return {"app_ref": win["app_ref"], "win_ref": win["win_ref"], "hwnd": win.get("hwnd"), "title": fresh.get("title", win.get("title", "")),
            "app": fresh.get("app", win.get("app", "")), "identity": fresh.get("identity", win.get("identity", "")),
            "exe": fresh.get("exe", win.get("exe", "")), "pid": fresh.get("pid", win.get("pid")),
            "bounds": fresh.get("bounds", win.get("bounds")), "foreground": bool(fresh.get("foreground")),
            "image_size": drv_result.get("image_size"), "source_size": drv_result.get("source_size"),
            "crop": drv_result.get("crop"), "capture_mode": drv_result.get("capture_mode", ""), "zoom": zoom,
            "ax": bool(ax), "elements": elements, "element_order": [e["id"] for e in shown], "created_at": time.time()}


def do_observe(drv: Any, win: dict[str, Any], cfg: dict[str, Any], *, ax: bool = False,
               zoom: list[int] | None = None, attach: bool = True, text_only: bool = False) -> tuple[dict[str, Any], str]:
    want_ax = bool(ax or text_only)
    out = shot_path(win["win_ref"], zoom=bool(zoom))
    try:
        result = drv.observe(win, str(out), ax=want_ax, zoom=zoom, max_long_edge=int(cfg.get("max_long_edge") or 1600),
                             max_image_bytes=int(cfg.get("max_image_bytes") or 2_097_152),
                             max_elements=int(cfg.get("max_elements") or 120), max_depth=int(cfg.get("max_depth") or 10))
    except DriverError as exc:
        raise CuaError(exc.code, exc.message) from None
    record = _record_from(result, win, zoom, want_ax)
    record["obs_id"] = state.save_observation(record)
    note = ""
    if attach and not text_only:
        ok, note = attach_image(out)
        record["attached"] = bool(ok)
    else:
        record["attached"] = False
        note = "screenshot saved: " + str(out) + (" (text-only mode)" if text_only else "")
    state.log_event("observe", obs=record["obs_id"], app=record["app_ref"], window=record["win_ref"],
                    image=record["image_size"], ax=len(record["elements"]), attached=record["attached"])
    return record, note


def format_ax(record: dict[str, Any], limit: int = 80) -> list[str]:
    ids = record.get("element_order") or []
    elements = record.get("elements") or {}
    if not ids:
        return ["ax: not read (pass --ax to read the accessibility tree)"] if not record.get("ax") else ["ax: no accessible elements returned"]
    lines = ["ax: " + str(len(ids)) + " elements; element ids are valid only for " + str(record.get("obs_id"))]
    for eid in ids[:limit]:
        el = elements.get(eid) or {}
        flags = []
        if el.get("patterns"):
            flags.append("/".join(str(p) for p in el["patterns"]))
        if not el.get("enabled", True):
            flags.append("disabled")
        tail = ("  [" + ",".join(flags) + "]") if flags else ""
        value = ("  value=" + repr(str(el.get("value"))[:80])) if el.get("value") not in (None, "") else ""
        bounds = el.get("bounds")
        where = ("  @" + str(bounds)) if bounds else ""
        lines.append(eid + " " + str(el.get("role", "")) + " " + repr(str(el.get("name", ""))[:100]) + where + value + tail)
    if len(ids) > limit:
        lines.append("... " + str(len(ids) - limit) + " more elements not shown")
    return lines


def map_point(obs: dict[str, Any], x: float, y: float, space: str = "pixels") -> list[int]:
    image = obs.get("image_size") or [0, 0]
    source = obs.get("source_size") or image
    crop = obs.get("crop") or [0, 0, source[0], source[1]]
    bounds = obs.get("bounds") or [0, 0, 0, 0]
    iw, ih = float(image[0]), float(image[1])
    if iw <= 0 or ih <= 0:
        raise CuaError("STALE_OBSERVATION", "this observation has no screenshot size; observe again")
    if space == "relative":
        if not (0 <= x <= 999 and 0 <= y <= 999):
            raise CuaError("INVALID_ARGUMENT", "relative coordinates are integers from 0 to 999")
        ix, iy = x / 1000.0 * iw, y / 1000.0 * ih
    else:
        if not (0 <= x < iw and 0 <= y < ih):
            raise CuaError("INVALID_ARGUMENT", "point [" + str(x) + "," + str(y) + "] is outside the observation image")
        ix, iy = float(x), float(y)
    sx = float(crop[0]) + ix * ((float(crop[2]) - float(crop[0])) / iw)
    sy = float(crop[1]) + iy * ((float(crop[3]) - float(crop[1])) / ih)
    screen_x = float(bounds[0]) + sx * ((float(bounds[2]) - float(bounds[0])) / float(source[0]))
    screen_y = float(bounds[1]) + sy * ((float(bounds[3]) - float(bounds[1])) / float(source[1]))
    x = max(int(bounds[0]), min(int(bounds[2]) - 1, int(round(screen_x))))
    y = max(int(bounds[1]), min(int(bounds[3]) - 1, int(round(screen_y))))
    return [x, y]


def summary_lines(obs: dict[str, Any], note: str, *, ax: bool) -> list[str]:
    image = obs.get("image_size") or [0, 0]
    lines = [str(obs.get("obs_id")) + "  app=" + str(obs.get("app")) + "  win=" + str(obs.get("win_ref"))
             + "  " + str(image[0]) + "x" + str(image[1]) + " px  foreground=" + ("yes" if obs.get("foreground") else "no"),
             "shot: " + note]
    if ax:
        lines.extend(format_ax(obs))
    return lines


def _bad(message: str) -> CuaError:
    return CuaError("INVALID_ARGUMENT", message)


def _coord_pair(raw: Any) -> tuple[float, float]:
    if isinstance(raw, list) and len(raw) == 2:
        try:
            return float(raw[0]), float(raw[1])
        except (TypeError, ValueError):
            pass
    raise _bad("a point must be [x, y]")


def _route(value: Any, default: str = "background") -> str:
    route = str(value or default)
    if route not in ("background", "system"):
        raise _bad("route must be 'background' or 'system'")
    return route


def _prepare(obs: dict[str, Any], name: str, arg: Any, siblings: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Validate one action and return (driver action, driver arguments, ledger fields without secrets)."""
    siblings = siblings or {}
    space = (arg.get("space", siblings.get("space", "pixels")) if isinstance(arg, dict) else siblings.get("space", "pixels"))
    if space not in ("pixels", "relative"):
        raise _bad("space must be 'pixels' or 'relative'")
    if name in ("click", "move"):
        if isinstance(arg, dict):
            x, y = _coord_pair([arg.get("x"), arg.get("y")])
            extra = {**siblings, **arg}
        else:
            x, y = _coord_pair(arg)
            extra = dict(siblings)
        screen = map_point(obs, x, y, space)
        args = {"screen": screen, "modifiers": extra.get("modifiers") or [], "route": _route(extra.get("route"))}
        if name == "move":
            args["route"] = _route(extra.get("route"), "system")
            return "move", args, {}
        args.update({"button": "left", "count": max(1, min(3, int(extra.get("count") or 1)))})
        return "click", args, {}
    if name in ("double_click", "right_click", "middle_click"):
        if isinstance(arg, dict):
            x, y = _coord_pair([arg.get("x"), arg.get("y")])
            extra = {**siblings, **arg}
        else:
            x, y = _coord_pair(arg)
            extra = dict(siblings)
        args = {"screen": map_point(obs, x, y, space), "modifiers": extra.get("modifiers") or [],
                "route": _route(extra.get("route")), "button": "left", "count": 2 if name == "double_click" else 1}
        if name == "right_click":
            args["button"] = "right"
        if name == "middle_click":
            args["button"] = "middle"
        return "click", args, {}
    if name == "drag":
        if isinstance(arg, dict) and "from" in arg and "to" in arg:
            start, end, extra = _coord_pair(arg["from"]), _coord_pair(arg["to"]), {**siblings, **arg}
        elif isinstance(arg, list) and len(arg) == 2:
            start, end, extra = _coord_pair(arg[0]), _coord_pair(arg[1]), dict(siblings)
        else:
            raise _bad("drag takes [[x1,y1],[x2,y2]] or {from,to}")
        args = {"screen_from": map_point(obs, *start, space), "screen_to": map_point(obs, *end, space),
                "modifiers": extra.get("modifiers") or [], "route": _route(extra.get("route"), "system")}
        return "drag", args, {}
    if name == "scroll":
        if not isinstance(arg, dict):
            raise _bad("scroll takes {direction, amount, at?}")
        extra = {**siblings, **arg}
        direction = str(extra.get("direction") or "down")
        if direction not in ("up", "down", "left", "right"):
            raise _bad("scroll direction must be up, down, left or right")
        amount = max(1, min(20, int(extra.get("amount") or 3)))
        at = extra.get("at")
        if at is None:
            image = obs.get("image_size") or [1, 1]
            x, y = image[0] / 2.0, image[1] / 2.0
        else:
            x, y = _coord_pair(at)
        args = {"screen": map_point(obs, x, y, space), "direction": direction, "amount": amount,
                "route": _route(extra.get("route"))}
        return "scroll", args, {}
    if name in ("type", "paste"):
        extra = {**siblings, **arg} if isinstance(arg, dict) else dict(siblings)
        text = extra.get("text") if isinstance(arg, dict) else arg
        if not isinstance(text, str):
            raise _bad(name + " takes a string or {text}")
        return name, {"text": text, "route": _route(extra.get("route"))}, {"chars": len(text)}
    if name == "key":
        extra = {**siblings, **arg} if isinstance(arg, dict) else dict(siblings)
        keys = extra.get("keys") if isinstance(arg, dict) else arg
        if not isinstance(keys, str) or not keys.strip():
            raise _bad("key takes a key or combination such as 'ctrl+s'")
        repeat = max(1, min(20, int(extra.get("repeat") or 1)))
        return "key", {"keys": keys.strip(), "repeat": repeat, "route": _route(extra.get("route"))}, {}
    if name in ("invoke", "set_value"):
        elements = obs.get("elements") or {}
        extra = {**siblings, **arg} if isinstance(arg, dict) else dict(siblings)
        eid = extra.get("id") if isinstance(arg, dict) else arg
        if not isinstance(eid, str) or eid not in elements:
            raise CuaError("AX_REQUIRED", "element " + str(eid) + " is not in the latest accessibility tree; run `freehand cua see --ax` again")
        el = elements[eid]
        args: dict[str, Any] = {"path": el.get("path") or [], "role": el.get("role", ""), "name": el.get("name", "")}
        if name == "set_value":
            text = extra.get("text") if isinstance(arg, dict) else None
            if not isinstance(text, str):
                raise _bad("set_value takes {id, text}")
            args["text"] = text
        return name, args, {}
    if name == "activate":
        return "activate", {"route": "background"}, {}
    raise CuaError("UNSUPPORTED_ACTION", "unknown action " + repr(name))


def _expect(obs: dict[str, Any]) -> dict[str, Any]:
    return {"_expect_hwnd": obs.get("hwnd"), "_expect_bounds": obs.get("bounds"),
            "_expect_identity": obs.get("identity")}


def _win_from(obs: dict[str, Any]) -> dict[str, Any]:
    return {k: obs.get(k) for k in ("win_ref", "hwnd", "app_ref", "title", "app", "identity", "exe", "pid", "bounds")}


def _parts(action: Any) -> tuple[str, Any, dict[str, Any]]:
    if not isinstance(action, dict) or not action:
        raise _bad("each action must be an object with an action name")
    names = [k for k in action if k not in ("space", "route")]
    if len(names) != 1:
        raise _bad("each action must have one action name, plus optional space/route fields")
    name = names[0]
    return name, action[name], {k: action[k] for k in ("space", "route") if k in action}


def _error_tail(lines: list[str], drv: Any, win: dict[str, Any], cfg: dict[str, Any], attach: bool,
                text_only: bool) -> None:
    try:
        fresh, note = do_observe(drv, win, cfg, ax=False, zoom=None, attach=attach, text_only=text_only)
        lines.append("state after error: " + fresh["obs_id"] + "; " + note)
    except Exception:  # noqa: BLE001 - the original error is the useful one
        pass


def _fail_at(lines: list[str], drv: Any, win: dict[str, Any], cfg: dict[str, Any], attach: bool, text_only: bool,
             idx: int, total: int, action: str, exc: CuaError) -> tuple[int, list[str]]:
    state.log_event("action", ok=False, action=action or "?", code=exc.code, error=exc.message[:300])
    lines.append(str(idx) + " ERR " + exc.code + ": " + exc.message + "; run stopped; " + str(total - idx)
                 + " action(s) not executed")
    _error_tail(lines, drv, win, cfg, attach, text_only)
    return 1, lines


def _run_batch(drv: Any, win: dict[str, Any], cfg: dict[str, Any], batch: list[dict[str, Any]], lines: list[str],
               total: int, attach: bool, text_only: bool) -> tuple[int, list[str]]:
    steps = [{"action": m["action"], "args": m["args"]} for m in batch]
    try:
        results = drv.dispatch_batch(win, steps)
    except DriverError as exc:
        first = batch[0]
        return _fail_at(lines, drv, win, cfg, attach, text_only, first["idx"], total, first["name"],
                        CuaError(exc.code, exc.message))
    if not isinstance(results, list):
        results = []
    for k, meta in enumerate(batch):
        res = results[k] if k < len(results) else {"ok": False, "code": "DRIVER_ERROR",
                                                   "message": "the driver returned no result for this action"}
        if not isinstance(res, dict):
            res = {"ok": False, "code": "DRIVER_ERROR", "message": "the driver returned a malformed result"}
        if res.get("ok") is False or res.get("dispatched") is False:
            exc = CuaError(str(res.get("code") or "DRIVER_ERROR"), str(res.get("message") or "the action failed"))
            return _fail_at(lines, drv, win, cfg, attach, text_only, meta["idx"], total, meta["name"], exc)
        ms = int(res.get("ms") or 0)
        state.log_event("action", ok=True, action=meta["name"], route=meta["route"], ms=ms, **meta["redacted"])
        lines.append(str(meta["idx"]) + " ok " + meta["name"] + " " + meta["route"] + " " + str(ms) + "ms")
    return 0, lines


def run_actions(obs_id: str, actions: Any, *, attach: bool = True, text_only: bool = False,
                auto_observe: bool = False) -> tuple[int, list[str]]:
    """Run an ordered action list against one observation. Stops at the first failure.

    Consecutive direct actions are sent to the driver in one batch (one helper process); observe steps are
    boundaries because they produce a new observation, element ids and coordinates.
    """
    cfg = require_enabled()
    obs = state.get_observation(obs_id)
    if obs is None:
        raise CuaError("STALE_OBSERVATION", "observation " + obs_id + " is no longer available; run `freehand cua see` again")
    if not isinstance(actions, list) or not actions:
        raise CuaError("INVALID_ARGUMENT", "actions must be a non-empty JSON array")
    limit = int(cfg.get("max_actions") or 24)
    if len(actions) > limit:
        raise CuaError("INVALID_ARGUMENT", "this run has " + str(len(actions)) + " actions; the limit is " + str(limit))
    drv = load_driver()
    ensure_allowed(drv, cfg, obs)
    ok, lease = state.acquire_lease(cfg)
    if not ok:
        raise CuaError("DESKTOP_LEASED_BY", "another session holds the desktop lease: " + str(lease.get("owner")))
    planned = list(actions)
    if auto_observe:
        last = planned[-1]
        if not (isinstance(last, dict) and "observe" in last):
            planned.append({"observe": {"attach": True}})
    total = len(planned)
    win = _win_from(obs)
    lines: list[str] = []
    i = 0
    while i < total:
        idx = i + 1
        pending: tuple[int, str, CuaError] | None = None
        batch: list[dict[str, Any]] = []
        while i < total:
            b_idx = i + 1
            try:
                name, arg, siblings = _parts(planned[i])
            except CuaError as exc:
                pending = (b_idx, "?", exc)
                break
            if name in ("observe", "wait"):
                break
            try:
                driver_action, driver_args, redacted = _prepare(obs, name, arg, siblings)
                route = driver_args.get("route", "background")
                if route == "system" and not state.system_input_allowed(cfg):
                    raise CuaError("SYSTEM_INPUT_BLOCKED", "system mouse/keyboard input is not allowed for this task. "
                                   "Ask the person to allow takeover in the Computer Use task dialog, or run "
                                   "`freehand computer-use enable --system-input`.")
                driver_args.update(_expect(obs))
            except (CuaError, DriverError) as exc:
                pending = (b_idx, name, exc if isinstance(exc, CuaError) else CuaError(exc.code, exc.message))
                break
            batch.append({"idx": b_idx, "name": name, "action": driver_action, "args": driver_args,
                          "redacted": redacted, "route": route})
            i += 1
        if batch:
            rc, lines = _run_batch(drv, win, cfg, batch, lines, total, attach, text_only)
            if rc:
                return rc, lines
            continue
        if pending is not None:
            b_idx, b_name, exc = pending
            return _fail_at(lines, drv, win, cfg, attach, text_only, b_idx, total, b_name, exc)
        # observe or wait
        try:
            name, arg, siblings = _parts(planned[i])
        except CuaError as exc:
            return _fail_at(lines, drv, win, cfg, attach, text_only, idx, total, "?", exc)
        if name == "observe":
            try:
                spec = arg if isinstance(arg, dict) else {}
                zoom = spec.get("zoom")
                if zoom is not None and (not isinstance(zoom, list) or len(zoom) != 4):
                    raise _bad("observe.zoom takes [x, y, w, h]")
                want = bool(spec.get("ax"))
                want_attach = attach and spec.get("attach", True) is not False
                obs, note = do_observe(drv, win, cfg, ax=want, zoom=[int(v) for v in zoom] if zoom else None,
                                       attach=want_attach, text_only=text_only)
                win = _win_from(obs)
                size = obs.get("image_size") or [0, 0]
                lines.append(str(idx) + " ok observe " + str(size[0]) + "x" + str(size[1]) + " -> " + obs["obs_id"]
                             + "; " + note)
            except (CuaError, DriverError) as exc:
                err = exc if isinstance(exc, CuaError) else CuaError(exc.code, exc.message)
                return _fail_at(lines, drv, win, cfg, attach, text_only, idx, total, "observe", err)
            i += 1
            continue
        # wait
        try:
            ms = int(arg)
        except (TypeError, ValueError):
            return _fail_at(lines, drv, win, cfg, attach, text_only, idx, total, "wait",
                            _bad("wait must be 0 to 10000 ms"))
        
        if ms < 0 or ms > 10_000:
            return _fail_at(lines, drv, win, cfg, attach, text_only, idx, total, "wait",
                            _bad("wait must be 0 to 10000 ms"))
        time.sleep(ms / 1000.0)
        state.log_event("action", ok=True, action="wait", ms=ms)
        lines.append(str(idx) + " ok wait " + str(ms) + "ms")
        i += 1
    return 0, lines
