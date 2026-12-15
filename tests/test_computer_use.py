"""Computer Use: policy, observation contract, batches, lease, redaction and CLI wiring (offline)."""
from __future__ import annotations

import io
import json
import sys
import time

import pytest

from freehand import cli, session
from freehand.computer_use import service, state
from freehand.computer_use.drivers.fake import FakeDriver


@pytest.fixture(autouse=True)
def cua_env(monkeypatch):
    monkeypatch.delenv("FREEHAND_SESSION", raising=False)
    monkeypatch.setenv("FREEHAND_CUA_DRIVER", "fake")


class TTY(io.StringIO):
    def isatty(self):
        return True


class Reader(io.StringIO):
    def isatty(self):
        return False


def enable(monkeypatch, capsys, app="app_calc", *flags):
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["computer-use", "enable", *flags]) == 0
    capsys.readouterr()
    assert cli.main(["computer-use", "allow", app]) == 0
    capsys.readouterr()


def make_session(tmp_path, monkeypatch, name="sess"):
    home = tmp_path / name
    home.mkdir(parents=True, exist_ok=True)
    (home / "transcript.json").write_text(json.dumps({"items": []}), encoding="utf-8")
    monkeypatch.setenv("FREEHAND_SESSION", str(home))
    return home


def shared(monkeypatch):
    drv = FakeDriver()
    monkeypatch.setattr(service, "load_driver", lambda: drv)
    return drv


def observe(monkeypatch, capsys, *, ax=True, tmp_path=None, window="win_a1"):
    if tmp_path is not None:
        make_session(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["cua", "see", "--app", "app_calc", "--window", window, "--ax" if ax else "--no-attach", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    return out["obs_id"]


def test_capability_is_absent_and_cli_disabled_until_the_person_enables_it(tmp_path, capsys):
    assert "Computer use" not in session.capabilities(tmp_path)
    assert cli.main(["cua", "apps"]) == 1
    assert "CUA_DISABLED" in capsys.readouterr().err
    assert not state.enabled()


def test_enable_installs_the_skill_and_capability_and_disable_removes_both(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    assert state.enabled()
    assert state.skill_path().is_file()
    skill = state.skill_path().read_text(encoding="utf-8")
    assert "name: computer-use" in skill and state.SKILL_MARKER in skill
    caps = session.capabilities(tmp_path)
    assert "- Computer use:" in caps and "cua help" in caps and "`see` command" in caps
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["computer-use", "disable"]) == 0
    capsys.readouterr()
    assert not state.enabled() and not state.skill_path().exists()
    assert "Computer use" not in session.capabilities(tmp_path)


def test_setup_commands_require_an_interactive_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", Reader())
    assert cli.main(["computer-use", "enable"]) == 1
    assert "TTY_REQUIRED" in capsys.readouterr().err and not state.enabled()
    assert cli.main(["cua", "help"]) == 0
    assert "freehand cua see" in capsys.readouterr().out
    assert cli.main(["cua", "help", "api"]) == 0
    assert "Action API" in capsys.readouterr().out


def test_observing_an_ungranted_app_is_refused_with_the_person_action(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["computer-use", "enable"]) == 0
    capsys.readouterr()
    assert cli.main(["cua", "see", "--app", "app_calc", "--window", "win_a1"]) == 1
    err = capsys.readouterr().err
    assert "APP_NOT_GRANTED" in err and "freehand computer-use allow app_calc" in err


def test_see_attaches_through_freehand_see_and_reuses_the_same_image_name(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    obs = observe(monkeypatch, capsys, tmp_path=None)
    assert obs.startswith("obs_")
    transcript = tmp_path / "sess" / "transcript.json"
    doc = json.loads(transcript.read_text(encoding="utf-8"))
    parts = [c for item in doc["items"] for c in (item.get("content") or []) if isinstance(c, dict)]
    images = [p for p in parts if p.get("type") == "input_image"]
    assert len(doc["items"]) == 1 and len(images) == 1
    assert "cua-screenshot-win_a1.png" in json.dumps(doc)
    # a second observation of the same window swaps the frame in place
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["cua", "see", "--app", "app_calc", "--window", "win_a1"]) == 0
    capsys.readouterr()
    doc2 = json.loads(transcript.read_text(encoding="utf-8"))
    images2 = [p for item in doc2["items"] for p in (item.get("content") or [])
               if isinstance(p, dict) and p.get("type") == "input_image"]
    assert len(doc2["items"]) == 1 and len(images2) == 1


def _obs_direct(drv, cfg, window="win_a1", ax=True):
    app_ref = "app_note" if window == "win_n1" else "app_calc"
    win = next(w for w in drv.list_windows(app_ref) if w["win_ref"] == window)
    service.ensure_allowed(drv, cfg, win)
    rec, _note = service.do_observe(drv, win, cfg, ax=ax, attach=False)
    return rec


def test_run_actions_dispatches_in_order_and_redacts_typed_text(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config())
    actions = [
        {"click": [100, 50]},
        {"click": [200, 100], "space": "relative"},
        {"invoke": "e1"},
        {"type": "TOP-SECRET-VALUE"},
        {"key": "ctrl+s"},
        {"scroll": {"direction": "down", "amount": 2}},
        {"wait": 1},
        {"observe": {"attach": False}},
    ]
    rc, lines = service.run_actions(rec["obs_id"], actions, attach=False)
    assert rc == 0, lines
    assert lines[0].startswith("1 ok click background") and lines[7].startswith("8 ok observe")
    dispatches = [entry for kind, entry in drv.calls if kind == "dispatch"]
    assert [d["action"] for d in dispatches] == ["click", "click", "invoke", "type", "key", "scroll"]
    assert dispatches[0]["args"]["screen"] == [300, 220]        # 320x200 image on a 640x480 window at (100,100)
    assert dispatches[1]["args"]["screen"] == [100 + round(200 / 1000 * 640), 100 + round(100 / 1000 * 480)]
    ledger = state.ledger_path().read_text(encoding="utf-8")
    assert "TOP-SECRET-VALUE" not in ledger
    typed = [json.loads(line) for line in ledger.splitlines() if json.loads(line).get("action") == "type"]
    assert typed and typed[0]["chars"] == len("TOP-SECRET-VALUE")


def test_a_stale_observation_stops_the_batch_and_attaches_a_fresh_state(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config())
    drv.windows["win_a1"]["bounds"] = [100, 100, 800, 580]
    rc, lines = service.run_actions(rec["obs_id"], [{"click": [10, 10]}, {"type": "never"}, {"wait": 5}], attach=False)
    assert rc == 1
    assert "ERR WINDOW_CHANGED" in lines[0] and "2 action(s) not executed" in lines[0]
    assert any(line.startswith("state after error: obs_") for line in lines[1:])
    assert not any(kind == "dispatch" and entry["action"] in ("type",) for kind, entry in drv.calls)


def test_unknown_actions_and_oversized_batches_are_rejected_before_dispatch(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config())
    rc, lines = service.run_actions(rec["obs_id"], [{"teleport": [1, 2]}], attach=False)
    assert rc == 1 and "ERR UNSUPPORTED_ACTION" in lines[0]
    with pytest.raises(service.CuaError) as exc:
        service.run_actions(rec["obs_id"], [{"wait": 0}] * 25, attach=False)
    assert exc.value.code == "INVALID_ARGUMENT"
    with pytest.raises(service.CuaError) as exc:
        service.run_actions(rec["obs_id"], {"wait": 0}, attach=False)
    assert exc.value.code == "INVALID_ARGUMENT"


def test_system_input_is_blocked_until_enabled_and_still_needs_the_foreground(monkeypatch, capsys):
    enable(monkeypatch, capsys)
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config())
    rc, lines = service.run_actions(rec["obs_id"], [{"click": [10, 10], "route": "system"}], attach=False)
    assert rc == 1 and "ERR SYSTEM_INPUT_BLOCKED" in lines[0]
    cfg = state.load_config()
    cfg["system_input"] = True
    state.save_config(cfg)
    rc, lines = service.run_actions(rec["obs_id"], [{"click": [10, 10], "route": "system"}], attach=False)
    assert rc == 0 and "ok click system" in lines[0]
    other = _obs_direct(drv, cfg, window="win_a2")
    rc, lines = service.run_actions(other["obs_id"], [{"click": [10, 10], "route": "system"}], attach=False)
    assert rc == 1 and "ERR FOREGROUND_REQUIRED" in lines[0]


def test_observation_ids_and_ax_ids_are_snapshot_scoped(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config(), ax=True)
    assert "e1" in rec["elements"]
    rc, lines = service.run_actions(rec["obs_id"], [{"invoke": "e99"}], attach=False)
    assert rc == 1 and "ERR AX_REQUIRED" in lines[0]
    # a new observation without AX has no element ids; the old ones are not carried over
    rec2, _ = service.do_observe(drv, next(w for w in drv.list_windows("app_calc") if w["win_ref"] == "win_a1"),
                                 state.load_config(), ax=False, attach=False)
    assert rec2["elements"] == {}
    rc, lines = service.run_actions(rec2["obs_id"], [{"invoke": "e1"}], attach=False)
    assert rc == 1 and "ERR AX_REQUIRED" in lines[0]


def test_only_one_session_holds_the_desktop_lease_and_it_expires(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch, "sess-a")
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config())
    rc, lines = service.run_actions(rec["obs_id"], [{"wait": 0}], attach=False)
    assert rc == 0 and state.get_lease()["owner"] == "sess-a"
    monkeypatch.setenv("FREEHAND_SESSION", str(make_session(tmp_path, monkeypatch, "sess-b")))
    # a foreign session is refused before any action runs
    with pytest.raises(service.CuaError) as exc:
        service.run_actions(rec["obs_id"], [{"wait": 0}], attach=False)
    assert exc.value.code == "DESKTOP_LEASED_BY"
    state.release_lease(force=True)
    lease = {"owner": "sess-a", "acquired_at": 1, "updated_at": 1, "expires_at": time.time() - 1}
    state._write_json(state.lease_path(), lease)
    assert state.acquire_lease(state.load_config())[0] is True


def test_map_point_handles_pixels_relative_and_zoom():
    obs = {"image_size": [320, 200], "source_size": [640, 480], "crop": [0, 0, 640, 480], "bounds": [100, 100, 740, 580]}
    assert service.map_point(obs, 0, 0) == [100, 100]
    assert service.map_point(obs, 100, 50) == [300, 220]
    assert service.map_point(obs, 999, 999, "relative") == [739, 579]
    zoomed = dict(obs, image_size=[320, 200], crop=[160, 80, 480, 320])
    assert service.map_point(zoomed, 0, 0) == [260, 180]
    with pytest.raises(service.CuaError):
        service.map_point(obs, 320, 0)
    with pytest.raises(service.CuaError):
        service.map_point(obs, 1000, 0, "relative")


def test_cli_run_reads_actions_from_stdin_and_returns_one_on_failure(monkeypatch, capsys):
    enable(monkeypatch, capsys)
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["cua", "see", "--app", "app_calc", "--window", "win_a1", "--ax", "--json"]) == 0
    obs = json.loads(capsys.readouterr().out)["obs_id"]
    monkeypatch.setattr(sys, "stdin", Reader(json.dumps([{"invoke": "e1"}, {"observe": {"attach": False}}])))
    assert cli.main(["cua", "run", "--obs", obs, "-"]) == 0
    out = capsys.readouterr().out
    assert "1 ok invoke background" in out and "2 ok observe" in out
    monkeypatch.setattr(sys, "stdin", Reader("{not json"))
    assert cli.main(["cua", "run", "--obs", obs, "-"]) == 1
    assert "INVALID_ARGUMENT" in capsys.readouterr().err


def test_text_only_see_attaches_nothing_and_returns_the_tree(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["cua", "see", "--app", "app_calc", "--window", "win_a1", "--text-only"]) == 0
    out = capsys.readouterr().out
    assert "text-only mode" in out and "e1 button 'Seven'" in out
    doc = json.loads((tmp_path / "sess" / "transcript.json").read_text(encoding="utf-8"))
    assert doc["items"] == []


def test_admin_grants_revoke_and_status(monkeypatch, capsys):
    enable(monkeypatch, capsys)
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["computer-use", "grants"]) == 0
    assert "app_calc" in capsys.readouterr().out
    assert cli.main(["computer-use", "status"]) == 0
    status = capsys.readouterr().out
    assert "computer use: enabled" in status and "system input: off" in status and "grants: 1" in status
    assert cli.main(["computer-use", "revoke", "app_calc"]) == 0
    capsys.readouterr()
    assert state.load_config()["grants"] == []


def test_ledger_records_failures_without_typed_text(monkeypatch, capsys):
    enable(monkeypatch, capsys)
    drv = shared(monkeypatch)
    rec = _obs_direct(drv, state.load_config())
    rc, lines = service.run_actions(rec["obs_id"], [{"type": "hunter2", "route": "system"}], attach=False)
    assert rc == 1 and "ERR SYSTEM_INPUT_BLOCKED" in lines[0]
    ledger = state.ledger_path().read_text(encoding="utf-8")
    assert "hunter2" not in ledger
    failed = [json.loads(line) for line in ledger.splitlines() if json.loads(line).get("ok") is False]
    assert failed and failed[-1]["code"] == "SYSTEM_INPUT_BLOCKED"


def enable_only(monkeypatch, capsys, *flags):
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["computer-use", "enable", *flags]) == 0
    capsys.readouterr()


def test_one_task_approval_covers_later_apps_and_system_input_without_more_dialogs(tmp_path, monkeypatch, capsys):
    enable_only(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch, "task-1")
    drv = shared(monkeypatch)
    drv.consent_response = {"choice": "allow", "allow_all": True, "system_input": True, "remember": False}
    rec = _obs_direct(drv, state.load_config())
    assert "e1" in rec["elements"] and len([k for k, _ in drv.calls if k == "consent"]) == 1
    token = state.get_session_token()
    assert token and token["apps"] == "all" and token["system_input"] is True
    assert state.load_config()["grants"] == []                 # not remembered across tasks
    # a second app inside the same task needs no dialog and system input needs no second approval
    other = _obs_direct(drv, state.load_config(), window="win_n1")
    assert other["app_ref"] == "app_note"
    note_window = next(w for w in drv.list_windows("app_note") if w["win_ref"] == "win_n1")
    assert note_window["foreground"] is False
    drv.windows["win_n1"]["foreground"] = True
    other = _obs_direct(drv, state.load_config(), window="win_n1")
    rc, lines = service.run_actions(other["obs_id"], [{"click": [10, 10], "route": "system"}], attach=False)
    assert rc == 0 and "ok click system" in lines[0]
    assert len([k for k, _ in drv.calls if k == "consent"]) == 1
    # disabling the capability clears the task approval
    monkeypatch.setattr(sys, "stdin", TTY())
    assert cli.main(["computer-use", "disable"]) == 0
    assert state.get_session_token() is None


def test_denying_or_not_remembering_keeps_the_task_scoped(tmp_path, monkeypatch, capsys):
    enable_only(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch, "task-2")
    drv = shared(monkeypatch)
    drv.consent_response = {"choice": "allow", "allow_all": False, "system_input": False, "remember": True}
    _obs_direct(drv, state.load_config())
    token = state.get_session_token()
    assert token["apps"] != "all" and token["identities"] == ["C:/Windows/calc.exe"]
    assert state.load_config()["grants"][0]["identity"] == "C:/Windows/calc.exe"
    # another app triggers one more dialog because the person chose only this app, and remembering saves it
    _obs_direct(drv, state.load_config(), window="win_n1")
    assert len([k for k, _ in drv.calls if k == "consent"]) == 2
    assert {g["identity"] for g in state.load_config()["grants"]} == {"C:/Windows/calc.exe", "C:/Windows/notepad.exe"}


def test_run_actions_batches_consecutive_actions_and_auto_observes(tmp_path, monkeypatch, capsys):
    enable(monkeypatch, capsys)
    make_session(tmp_path, monkeypatch)
    drv = shared(monkeypatch)
    batches = []
    original = drv.dispatch_batch

    def record(win, steps):
        batches.append([s["action"] for s in steps])
        return original(win, steps)

    drv.dispatch_batch = record
    rec = _obs_direct(drv, state.load_config())
    rc, lines = service.run_actions(rec["obs_id"], [{"click": [10, 10]}, {"type": "hi"}, {"key": "enter"}],
                                    attach=False, auto_observe=True)
    assert rc == 0 and len(lines) == 4
    assert lines[3].startswith("4 ok observe 320x200 -> obs_")
    assert batches == [["click", "type", "key"]]             # one batch for all direct actions
    assert [d["action"] for k, d in drv.calls if k == "dispatch"] == ["click", "type", "key"]
