"""The memory panel's data: what `q` knows about one project, read-only.

`q` lives in the person's home rather than in this package, so every failure
here is data, never an exception: a missing tool draws an install hint in the
panel instead of an error dialog over the conversation.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from freehand.runtime import osutil

TIMEOUT_S = 8.0
CACHE_S = 2.0          # reopening the panel should not re-run `q` twice in a row

_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def q_script() -> Path | None:
    script = Path.home() / ".freehand" / "memory" / "q.py"
    return script if script.is_file() else None


def command() -> list[str] | None:
    """How to run q here. The script first: a .cmd shim would open a console window."""
    script = q_script()
    if script:
        return [sys.executable, str(script), "panel", "--json"]
    exe = shutil.which("q")
    if exe:
        return [exe, "panel", "--json"]
    return None


def _run(cmd: list[str], cwd: Path) -> dict[str, Any]:
    # Files, not pipes: a child of q that outlives it would hold a pipe open and
    # make this wait for the timeout (the same reason hooks.py uses files).
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.run(cmd, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=out,
                              stderr=err, timeout=TIMEOUT_S, **osutil.hidden_run_kwargs())
        out.seek(0)
        err.seek(0)
        said = out.read().decode("utf-8", "replace")
        problem = err.read().decode("utf-8", "replace")
    if proc.returncode != 0:
        return {"installed": True, "error": (problem or said or "q failed").strip()[-400:]}
    try:
        data = json.loads(said)
    except ValueError:
        return {"installed": True, "error": "q returned no JSON"}
    data["installed"] = True
    data["indexing"] = indexing(cwd)
    return data


def panel(cwd: Path) -> dict[str, Any]:
    key = str(cwd)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        hit[1]["indexing"] = indexing(cwd)
        return hit[1]
    cmd = command()
    if cmd is None:
        data: dict[str, Any] = {
            "installed": False,
            "reason": "q is not installed",
            "install": "run install.py from the freehand-memory folder",
        }
    else:
        try:
            data = _run(cmd, cwd)
        except (OSError, subprocess.SubprocessError) as exc:
            data = {"installed": True, "error": str(exc)[-400:]}
    if not data.get("error"):
        _cache[key] = (time.time(), data)
    return data


# An index started from the panel. No queue, no retries: one per project, and
# the panel polls `panel` until the graph appears.
_jobs: dict[str, float] = {}
JOB_TTL_S = 1800.0


def indexing(cwd: Path) -> bool:
    started = _jobs.get(str(cwd))
    return bool(started and time.time() - started < JOB_TTL_S)


def start_index(cwd: Path) -> dict[str, Any]:
    script = q_script()
    if script is None:
        return {"started": False, "reason": "q is not installed"}
    if indexing(cwd):
        return {"started": False, "reason": "already indexing"}
    try:
        subprocess.run([sys.executable, str(script), "init"], cwd=str(cwd), timeout=20,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, **osutil.hidden_run_kwargs())
        subprocess.Popen([sys.executable, str(script), "index"], cwd=str(cwd), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         **osutil.detached_popen_kwargs())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"started": False, "reason": str(exc)[-200:]}
    _jobs[str(cwd)] = time.time()
    return {"started": True}
