"""Settings, grants, lease, observations and ledger for FreeHand Computer Use."""
from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path
from typing import Any, Iterator

from freehand.runtime import auth, osutil

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "system_input": False,
    "grants": [],
    "lease_idle_s": 600,
    "max_long_edge": 1600,
    "max_image_bytes": 2_097_152,
    "max_elements": 120,
    "max_depth": 10,
    "max_actions": 24,
}
SKILL_MARKER = "<!-- freehand-computer-use -->"
BUNDLED_SKILL = Path(__file__).resolve().parent / "skills" / "computer-use" / "SKILL.md"
KEEP_OBSERVATIONS = 12


def root() -> Path:
    return auth.home() / "cua"


def config_path() -> Path:
    return root() / "config.json"


def skill_path() -> Path:
    return auth.home() / "skills" / "computer-use" / "SKILL.md"


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    osutil.atomic_write_text(path, json.dumps(data, indent=1, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def locked() -> Iterator[None]:
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with osutil.file_lock(root() / "cua.lock", exclusive=True, blocking=True):
        yield


def load_config() -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    raw = _read_json(config_path(), {})
    if isinstance(raw, dict):
        for key in cfg:
            if key in raw:
                cfg[key] = raw[key]
    if not isinstance(cfg.get("grants"), list):
        cfg["grants"] = []
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    _write_json(config_path(), cfg)


def enabled() -> bool:
    return bool(load_config().get("enabled"))


def install_skill() -> str:
    """Copy the bundled skill into the user's skills folder. Never overwrite a file FreeHand did not write."""
    target = skill_path()
    if target.exists():
        text = target.read_text(encoding="utf-8", errors="replace")
        if SKILL_MARKER not in text:
            return "kept existing skill at " + str(target)
        return "skill already installed"
    if not BUNDLED_SKILL.is_file():
        return "bundled skill is missing"
    target.parent.mkdir(parents=True, exist_ok=True)
    osutil.atomic_write_text(target, BUNDLED_SKILL.read_text(encoding="utf-8"))
    return "skill installed at " + str(target)


def remove_skill() -> str:
    target = skill_path()
    if not target.is_file():
        return "no skill installed"
    text = target.read_text(encoding="utf-8", errors="replace")
    if SKILL_MARKER not in text:
        return "left modified skill in place"
    target.unlink()
    return "skill removed"


def set_enabled(flag: bool, *, system_input: bool | None = None) -> tuple[dict[str, Any], str]:
    with locked():
        cfg = load_config()
        cfg["enabled"] = bool(flag)
        if system_input is not None:
            cfg["system_input"] = bool(system_input)
        save_config(cfg)
        if not flag:
            _clear_sessions_locked()
            try:
                lease_path().unlink()
            except OSError:
                pass
    note = install_skill() if flag else remove_skill()
    return cfg, note


def _identity(app: dict[str, Any]) -> str:
    return str(app.get("identity") or app.get("exe") or app.get("name") or "").strip()


def is_granted(cfg: dict[str, Any], app: dict[str, Any]) -> bool:
    identity = _identity(app).lower()
    return any(str(g.get("identity", "")).lower() == identity for g in cfg.get("grants", []) if identity)


def grant_app(app: dict[str, Any]) -> dict[str, Any]:
    with locked():
        cfg = load_config()
        if not is_granted(cfg, app):
            cfg["grants"].append({"app_ref": app.get("app_ref", ""), "name": app.get("name", ""),
                                  "identity": _identity(app), "exe": app.get("exe", ""), "added_at": time.time()})
            save_config(cfg)
    return cfg


def revoke_grant(key: str) -> int:
    wanted = key.strip().lower()
    with locked():
        cfg = load_config()
        kept = [g for g in cfg.get("grants", [])
                if wanted not in (str(g.get("app_ref", "")).lower(), str(g.get("identity", "")).lower(),
                                  str(g.get("name", "")).lower())]
        removed = len(cfg.get("grants", [])) - len(kept)
        cfg["grants"] = kept
        save_config(cfg)
    return removed


# ---- session identity and lease ------------------------------------------------------------------------------- #
def session_home() -> Path | None:
    raw = (os.environ.get("FREEHAND_SESSION") or "").strip()
    if raw and Path(raw).is_dir():
        return Path(raw)
    return None


def owner() -> str:
    home = session_home()
    return home.name if home else "cli"


def lease_path() -> Path:
    return root() / "lease.json"


def get_lease(cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    lease = _read_json(lease_path(), None)
    if not isinstance(lease, dict):
        return None
    if float(lease.get("expires_at") or 0) <= time.time():
        return None
    return lease


def acquire_lease(cfg: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    """Take or refresh the single desktop lease. Returns (ok, lease); a foreign active lease is returned as-is."""
    cfg = cfg or load_config()
    now = time.time()
    with locked():
        lease = get_lease(cfg)
        if lease is not None and lease.get("owner") != owner():
            return False, lease
        lease = {"owner": owner(), "acquired_at": (lease or {}).get("acquired_at", now), "updated_at": now,
                 "expires_at": now + int(cfg.get("lease_idle_s") or 600)}
        _write_json(lease_path(), lease)
        return True, lease


def release_lease(force: bool = False) -> bool:
    with locked():
        lease = get_lease()
        if lease is None:
            return True
        if not force and lease.get("owner") != owner():
            return False
        try:
            lease_path().unlink()
        except OSError:
            pass
        return True


# ---- observations ---------------------------------------------------------------------------------------------- #
def observations_path() -> Path:
    return root() / "observations.json"


def load_observations() -> dict[str, Any]:
    data = _read_json(observations_path(), {})
    return data if isinstance(data, dict) else {}


def next_observation_id(obs: dict[str, Any]) -> str:
    return "obs_" + str(int(obs.get("created_at", 0) * 1000) % 10_000_000) + "_" + str(len(obs) + 1)


def save_observation(record: dict[str, Any]) -> str:
    with locked():
        data = load_observations()
        obs_id = "obs_" + str(int(time.time() * 1000) % 10_000_000) + "_" + str(len(data) + 1)
        record["obs_id"] = obs_id
        data[obs_id] = record
        if len(data) > KEEP_OBSERVATIONS:
            ordered = sorted(data.items(), key=lambda kv: float(kv[1].get("created_at") or 0))
            for key, _ in ordered[:len(data) - KEEP_OBSERVATIONS]:
                data.pop(key, None)
        _write_json(observations_path(), data)
        return obs_id


def get_observation(obs_id: str) -> dict[str, Any] | None:
    data = load_observations().get(obs_id)
    return data if isinstance(data, dict) else None


# ---- ledger ---------------------------------------------------------------------------------------------------- #
def ledger_path() -> Path:
    return root() / "ledger.jsonl"


def log_event(kind: str, **fields: Any) -> None:
    entry = {"ts": round(time.time(), 3), "kind": kind, "owner": owner(), **fields}
    try:
        root().mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(ledger_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # an audit write must never break the action itself



# ---- task consent tokens --------------------------------------------------------------------------------------- #
SESSION_TTL_S = 12 * 3600


def sessions_dir() -> Path:
    return root() / "sessions"


def session_token_path(who: str | None = None) -> Path:
    who = who or owner()
    safe = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in who)[:80] or "cli"
    return sessions_dir() / (safe + ".json")


def get_session_token() -> dict[str, Any] | None:
    token = _read_json(session_token_path(), None)
    if not isinstance(token, dict):
        return None
    if float(token.get("expires_at") or 0) <= time.time():
        return None
    return token


def _clear_sessions_locked() -> None:
    folder = sessions_dir()
    if not folder.is_dir():
        return
    for path in folder.glob("*.json"):
        try:
            path.unlink()
        except OSError:
            pass


def clear_session_tokens() -> None:
    with locked():
        _clear_sessions_locked()


def is_allowed(cfg: dict[str, Any], app: dict[str, Any]) -> bool:
    """Saved grant, or a task-scoped approval that covers this app."""
    if is_granted(cfg, app):
        return True
    token = get_session_token()
    if not token:
        return False
    if token.get("apps") == "all":
        return True
    wanted = _identity(app).lower()
    return wanted in {str(i).lower() for i in token.get("identities", [])}


def system_input_allowed(cfg: dict[str, Any]) -> bool:
    if cfg.get("system_input"):
        return True
    token = get_session_token()
    return bool(token and token.get("system_input"))


def grant_session(app: dict[str, Any], *, allow_all: bool = True, system_input: bool = False,
                  remember: bool = False) -> dict[str, Any]:
    """Record the person's one-click answer for this task, optionally remembering it for future tasks."""
    now = time.time()
    identity = _identity(app)
    with locked():
        cfg = load_config()
        previous = get_session_token() or {}
        if allow_all or previous.get("apps") == "all":
            apps: Any = "all"
            identities: list[str] = []
        else:
            identities = [str(i) for i in previous.get("identities", [])]
            if identity and identity.lower() not in {i.lower() for i in identities}:
                identities.append(identity)
            apps = identities
        token = {"session": owner(), "created_at": previous.get("created_at", now), "expires_at": now + SESSION_TTL_S,
                 "apps": apps, "identities": identities, "system_input": bool(system_input or previous.get("system_input"))}
        _write_json(session_token_path(), token)
        if remember:
            if not is_granted(cfg, app) and identity:
                cfg["grants"].append({"app_ref": app.get("app_ref", ""), "name": app.get("name", ""),
                                      "identity": identity, "exe": app.get("exe", ""), "added_at": now})
            if system_input:
                cfg["system_input"] = True
            save_config(cfg)
    return token

def capability_line(command: str) -> str | None:
    """One native row for session.capabilities(), only while Computer Use is enabled."""
    if not enabled():
        return None
    return ("- Computer use: desktop apps and windows through `" + command + "`; each app is approved by the "
            "person; the `see` command attaches a window screenshot like `freehand see`.")
