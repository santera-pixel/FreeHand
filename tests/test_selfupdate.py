"""Updating an installed Freehand from the interface: what Settings > About runs, and what it shows."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from pathlib import Path

from freehand import selfupdate, server
from repl_driver import wait_until


def installed(tmp_path: Path) -> tuple[Path, Path]:
    """A uv tool installation's layout: a prefix with uv's receipt and the package in its site-packages."""
    prefix = tmp_path / "tools" / "freehand-ai"
    pkg = prefix / "lib" / "python3.12" / "site-packages" / "freehand" / "__init__.py"
    pkg.parent.mkdir(parents=True)
    (prefix / "uv-receipt.toml").write_text("")
    return prefix, pkg


def test_an_update_runs_in_the_background_and_keeps_what_it_printed(tmp_path, monkeypatch):
    prefix, pkg = installed(tmp_path)
    printed = ["Collecting freehand-ai", "Successfully installed freehand-ai-0.2.0"]
    spawned = []

    class FakeProc:
        def __init__(self, argv):
            spawned.append(argv)
            self.stdout = iter([line + "\n" for line in printed])
            self.code = 0

        def wait(self):
            return self.code

    updater = selfupdate.Updater(prefix, pkg, windows=False, popen=lambda argv, **kw: FakeProc(argv),
                                 which=lambda name: "/usr/bin/" + name)
    assert updater.snapshot()["state"] == "idle"
    state = updater.start()
    assert state["state"] == "running"
    wait_until(lambda: updater.snapshot()["state"] == "done", what="the update to finish")
    done = updater.snapshot()
    assert spawned == [["uv", "tool", "upgrade", "freehand-ai"]]
    assert done["command"] == "uv tool upgrade freehand-ai" and done["code"] == 0
    assert done["output"] == printed and "Restart Freehand" in done["message"]


def test_a_failed_update_says_so_with_the_its_last_line(tmp_path, monkeypatch):
    prefix, pkg = installed(tmp_path)

    class FakeProc:
        stdout = iter(["error: no such remote 'origin'\n"])

        def wait(self):
            return 2

    updater = selfupdate.Updater(prefix, pkg, windows=False, popen=lambda argv, **kw: FakeProc(),
                                 which=lambda name: "/usr/bin/" + name)
    updater.start()
    wait_until(lambda: updater.snapshot()["state"] == "failed", what="the update to fail")
    failed = updater.snapshot()
    assert failed["code"] == 2 and "exit code 2" in failed["message"]
    assert "no such remote" in failed["message"] and failed["output"] == ["error: no such remote 'origin'"]


def test_a_source_checkout_and_a_bundled_desktop_copy_are_not_updated(tmp_path, monkeypatch):
    pkg = tmp_path / "src" / "freehand" / "__init__.py"
    pkg.parent.mkdir(parents=True)
    source = selfupdate.Updater(tmp_path, pkg).start()
    assert source["state"] == "unavailable" and "git pull" in source["message"]
    prefix, pkg = installed(tmp_path)
    monkeypatch.setattr(selfupdate.sys, "frozen", True, raising=False)
    desktop = selfupdate.Updater(prefix, pkg).start()
    assert desktop["state"] == "unavailable" and "Desktop" in desktop["message"]


def test_an_update_already_running_is_not_started_twice(tmp_path, monkeypatch):
    prefix, pkg = installed(tmp_path)
    release = threading.Event()
    started = threading.Event()

    class SlowProc:
        def __init__(self, argv):
            started.set()

        def wait(self):
            release.wait(10)
            return 0

        stdout = iter([])

    updater = selfupdate.Updater(prefix, pkg, windows=False, popen=lambda argv, **kw: SlowProc(argv),
                                 which=lambda name: "/usr/bin/" + name)
    assert updater.start()["state"] == "running"
    assert started.wait(5)
    assert updater.start()["state"] == "running"
    release.set()
    wait_until(lambda: updater.snapshot()["state"] == "done", what="the update to finish")


def test_on_windows_the_update_waits_for_this_process_to_end(tmp_path, monkeypatch):
    prefix, pkg = installed(tmp_path)
    scripts = []

    def fake_detached(argv, **kw):
        scripts.append(Path(argv[-1]).read_text(encoding="utf-8-sig"))

    monkeypatch.setattr(selfupdate.tempfile, "gettempdir", lambda: str(tmp_path))
    updater = selfupdate.Updater(prefix, pkg, windows=True, detached=fake_detached)
    state = updater.start()
    assert state["state"] == "deferred"
    assert str(tmp_path / "freehand-update.log") in state["message"]
    assert len(scripts) == 1
    script = scripts[0]
    assert "Wait-Process -Id " + str(os.getpid()) in script
    assert "& 'uv' 'tool' 'upgrade' 'freehand-ai' *> $log" in script
    assert "Add-Content -Path $log -Value ('exit code ' + $LASTEXITCODE)" in script


def test_the_page_sees_and_starts_the_update(tmp_path):
    httpd, hub = server.make_server(tmp_path)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    headers = {"Authorization": f"Bearer {hub.token}", "Content-Type": "application/json"}

    def call(path, body=None):
        req = urllib.request.Request(base + path, headers=headers, method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read() or b"{}")

    try:
        shown = call("/api/settings")
        assert shown["update"]["state"] == "idle" and shown["update"]["output"] == []
        # this checkout is a source checkout: the page is told so, not shown a command that would fail
        answer = call("/api/update", {})
        assert answer["ok"] is False
        assert answer["update"]["state"] == "unavailable" and "git pull" in answer["update"]["message"]
        assert call("/api/update") == answer["update"]
        assert call("/api/settings")["update"]["state"] == "unavailable"
    finally:
        httpd.shutdown()
        httpd.server_close()
