"""Upgrading an installed Freehand: the command `freehand update` runs.

The Settings > About page runs the same update in the background and shows what it printed. Windows locks the
files of the running installation, so there the update is handed to a PowerShell helper that waits for this
process to end and then runs the command itself; the server closes so that the helper can do its work.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from freehand.runtime import osutil

DIST = "freehand-ai"                 # the distribution name; the command and the package are called freehand
SOURCE = "git+https://github.com/santera-pixel/FreeHand"   # this fork; upstream is microsoft/FreeHand
OUTPUT_LINES = 300


def update_command(prefix: Path, package_file: Path, source: str = SOURCE) -> list[str] | None:
    """How to upgrade this installation, judged by what installed it; None for a source checkout."""
    if "site-packages" not in package_file.resolve().parts:
        return None
    if (prefix / "uv-receipt.toml").exists():
        return ["uv", "tool", "upgrade", DIST]
    if (prefix / "pipx_metadata.json").exists():
        return ["pipx", "upgrade", DIST]
    # pip keeps an installation from a Git URL whose version has not changed, which is most new commits
    return [sys.executable, "-m", "pip", "install", "--upgrade", "--force-reinstall", source]


class Updater:
    """One installation's update, started from the interface: idle, running, done, failed, deferred or unavailable.

    A snapshot is plain JSON for the page: the state, a sentence to show, the command and the last lines it printed."""

    def __init__(self, prefix: Path | None = None, package_file: Path | None = None, *,
                 windows: bool | None = None, popen: Any = None, which: Any = None, detached: Any = None) -> None:
        import freehand
        self.prefix = prefix or Path(sys.prefix)
        self.package_file = package_file or Path(freehand.__file__)
        # what the update starts and waits with; tests put their own in
        self.windows = osutil.WINDOWS if windows is None else windows
        self.popen = popen or subprocess.Popen
        self.which = which or shutil.which
        self.detached = detached or osutil.popen_detached
        self.lock = threading.RLock()          # start() holds it while _set() is called
        self.state = "idle"
        self.message = ""
        self.command: str | None = None
        self.output: list[str] = []
        self.code: int | None = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {"state": self.state, "message": self.message, "command": self.command,
                    "output": list(self.output), "code": self.code}

    def _set(self, state: str, message: str, code: int | None = None) -> None:
        with self.lock:
            self.state, self.message, self.code = state, message, code

    def start(self, source: str = SOURCE) -> dict[str, Any]:
        """Begin an update unless one is already under way; returns the state it is now in."""
        from freehand import __version__
        with self.lock:
            if self.state == "running":
                return self.snapshot()
            self.state, self.message, self.code, self.output = "idle", "", None, []
            cmd = update_command(self.prefix, self.package_file, source)
            if getattr(sys, "frozen", False):
                self._set("unavailable", "This Freehand ships with Freehand Desktop; update it in Desktop or "
                                         "rebuild your local Beta.")
            elif cmd is None:
                root = Path(self.package_file).resolve().parents[2]
                self._set("unavailable", f"Freehand {__version__} runs from a source checkout at {root}; "
                                         "update it with git pull.")
            elif self.windows:
                self.command = " ".join(cmd)
                if self._defer(cmd):
                    self._set("deferred", "Freehand closes now and updates itself in the background. "
                                          f"Start it again in a moment to use the new version; what the update "
                                          f"prints is written to {self._log_path()}.")
                else:
                    self._spawn(cmd)
            elif not Path(cmd[0]).is_absolute() and not self.which(cmd[0]):
                self.command = " ".join(cmd)
                self._set("failed", f"Freehand was installed with {cmd[0]}, which is not on PATH. "
                                    f"Run: {' '.join(cmd)}", 127)
            else:
                self._spawn(cmd)
            return self.snapshot()

    def _log_path(self) -> Path:
        return Path(tempfile.gettempdir()) / "freehand-update.log"

    def _defer(self, cmd: list[str]) -> bool:
        """On Windows the running installation cannot replace itself: a helper runs the command once this process
        has ended. True when the helper was started."""
        quoted = " ".join("'" + a.replace("'", "''") + "'" for a in cmd)
        log = str(self._log_path()).replace("'", "''")
        script = Path(tempfile.gettempdir()) / f"freehand-update-{os.getpid()}.ps1"
        body = chr(10).join([
            "$ErrorActionPreference = 'Continue'",
            f"$log = '{log}'",
            f"try {{ Wait-Process -Id {os.getpid()} -Timeout 300 -ErrorAction SilentlyContinue }} catch {{}}",
            f"& {quoted} *> $log",
            "Add-Content -Path $log -Value ('exit code ' + $LASTEXITCODE)",
        ])
        try:
            script.write_text(body, encoding="utf-8-sig")
            self.detached(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                          cwd=str(script.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
            return True
        except OSError:
            return False

    def _spawn(self, cmd: list[str]) -> None:
        self.command = " ".join(cmd)
        self._set("running", f"Updating with: {self.command}")
        threading.Thread(target=self._run, args=(cmd,), name="freehand-update", daemon=True).start()

    def _run(self, cmd: list[str]) -> None:
        try:
            proc = self.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              text=True, encoding="utf-8", errors="replace", bufsize=1)
        except OSError as exc:
            self._set("failed", f"The update could not start: {exc}", 127)
            return
        assert proc.stdout is not None
        for line in proc.stdout:
            with self.lock:
                self.output = (self.output + [line.rstrip()])[-OUTPUT_LINES:]
        code = proc.wait()
        if code == 0:
            self._set("done", "Updated. Restart Freehand to use the new version.", 0)
        else:
            tail = self.output[-1] if self.output else ""
            self._set("failed", f"The update failed (exit code {code})." + (f" {tail}" if tail else ""), code)
