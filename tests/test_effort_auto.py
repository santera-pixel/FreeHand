"""Agent-aware reasoning effort: `auto` starts at the lowest level the model takes, the agent raises it with
`freehand effort LEVEL` for the rest of this user request, failing bash commands raise it a rung, and the mode is
announced in a tail message (never the system prompt, so switching keeps the cached prefix)."""
import argparse
import json
from types import SimpleNamespace

from freehand import cli, session
from freehand.runtime import agent as runtime_agent
from freehand.runtime import providers


def _session_dir(path, effort="auto"):
    d = path / "sess"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"model": "some/model", "api_base": "https://openrouter.ai/api/v1",
                                               "reasoning_effort": effort}), encoding="utf-8")
    return d


def _agent(directory, effort="auto", **cfg):
    a = object.__new__(runtime_agent.Agent)     # only the fields resolve_effort and note_effort_mode read
    a.h = directory
    a.cfg = {"reasoning_effort": effort, **cfg}
    a.request_effort = None
    a.auto_effort = None
    a.meta = {}
    a.notes = []
    return a


def test_auto_is_offered_for_any_reasoning_model_and_starts_at_its_lowest_level():
    assert session.offered_base(["low", "high", "max"]) == "low"
    assert session.offered_base(["none", "high"]) == "high"
    assert session.offered_base(["none"]) is None
    assert session.auto_options(["none", "high"]) == {"effort_auto_base": "high",
                                                       "effort_auto_levels": ["none", "high"]}
    unknown = {"api_base": "https://example.invalid/v1", "model": "no-such-model"}
    assert session.effort_offered(unknown) == ["low", "medium", "high", "xhigh", "max", "auto"]
    assert session.fit_effort("auto", ["none", "high"]) == "auto"
    assert session.fit_effort("auto", ["none"]) == "none"              # no reasoning level offered: thinking off
    assert session.fit_effort("high", ["low", "high"]) == "high"       # fixed levels are untouched


def test_cli_effort_writes_the_request_only_in_auto_mode(tmp_path, monkeypatch):
    d = _session_dir(tmp_path)
    monkeypatch.setenv("FREEHAND_SESSION", str(d))
    assert cli.cmd_effort(argparse.Namespace(level="high", session=None)) == 0
    assert (d / "effort.request").read_text(encoding="utf-8") == "high"
    assert cli.cmd_effort(argparse.Namespace(level="auto", session=None)) == 0
    assert (d / "effort.request").read_text(encoding="utf-8") == "auto"
    assert cli.cmd_effort(argparse.Namespace(level="huge", session=None)) == 2

    fixed = _session_dir(tmp_path / "fixed", effort="max")
    assert cli.cmd_effort(argparse.Namespace(level="high", session=str(fixed))) == 1
    assert not (fixed / "effort.request").exists()


def test_resolve_effort_is_sticky_until_reset(tmp_path):
    d = _session_dir(tmp_path)
    a = _agent(d)
    assert a.resolve_effort() == "low"                      # auto starts at the base
    (d / "effort.request").write_text("high", encoding="utf-8")
    assert a.resolve_effort() == "high"                     # picked up before the next call
    assert not (d / "effort.request").exists()              # and consumed
    assert a.resolve_effort() == "high"                     # sticky for the rest of the request
    (d / "effort.request").write_text("max", encoding="utf-8")
    assert a.resolve_effort() == "max"
    (d / "effort.request").write_text("auto", encoding="utf-8")
    assert a.resolve_effort() == "low"                      # the agent drops back
    (d / "effort.request").write_text("max", encoding="utf-8")
    assert a.resolve_effort() == "max"
    a.auto_effort = None                                    # what a new user message does
    assert a.resolve_effort() == "low"


def test_resolve_effort_is_inactive_for_a_fixed_level(tmp_path):
    a = _agent(_session_dir(tmp_path), effort="max")
    (a.h / "effort.request").write_text("low", encoding="utf-8")
    assert a.resolve_effort() is None
    assert a.request_effort is None


def test_failing_bash_commands_raise_the_effort_a_rung(tmp_path):
    levels = ["low", "medium", "high", "xhigh", "max"]
    a = _agent(tmp_path, effort_auto_base="low", effort_auto_levels=levels)
    assert a.resolve_effort() == "low"                      # no failures: the base level
    a.meta["bash_fail_streak"] = 1
    assert a.resolve_effort() == "low"                      # one failure: not yet
    a.meta["bash_fail_streak"] = 2
    assert a.resolve_effort() == "medium"                   # two in a row: the next level offered
    a.meta["bash_fail_streak"] = 4
    assert a.resolve_effort() == "high"
    a.meta["bash_fail_streak"] = 12
    assert a.resolve_effort() == "high"                     # never above high on its own
    (tmp_path / "effort.request").write_text("low", encoding="utf-8")
    assert a.resolve_effort() == "low"                      # an explicit request wins over the safety rung
    a.auto_effort = None
    a.cfg["effort_auto_base"] = "high"
    a.cfg["effort_auto_levels"] = ["none", "high"]
    a.meta["bash_fail_streak"] = 2
    assert a._safety_effort("high", "high") == "high"       # nothing offered above the base: stays


def test_note_effort_mode_is_a_tail_note_once_per_mode_change(tmp_path):
    a = _agent(tmp_path, effort="high")                     # a fixed session gets no note
    a.note_effort_mode()
    assert a.notes == [] and a.meta["effort_mode_noted"] == "high"
    a.cfg["reasoning_effort"] = "auto"
    a.cfg["effort_auto_base"] = "high"
    a.note_effort_mode()
    assert len(a.notes) == 1 and "starts at `high`" in a.notes[0] and "effort" in a.notes[0]
    a.note_effort_mode()
    assert len(a.notes) == 1                                # said once
    a.cfg["reasoning_effort"] = "max"
    a.note_effort_mode()
    assert len(a.notes) == 2 and "fixed at max" in a.notes[1]
    a.cfg["reasoning_effort"] = "auto"
    a.note_effort_mode()
    assert len(a.notes) == 3 and "agent-aware" in a.notes[2]


def test_effort_note_names_the_base_and_the_command():
    note = runtime_agent.effort_note("high")
    assert "starts at `high`" in note and "returns to `high`" in note and "effort" in note


def test_provider_sends_the_resolved_level_never_auto():
    dummy = SimpleNamespace(cfg={"reasoning_effort": "auto"}, request_effort="high")
    assert providers._effort(dummy) == "high"
    dummy.request_effort = None
    assert providers._effort(dummy) == "low"                # auto without a resolution never reaches a provider
    assert providers._effort(SimpleNamespace(cfg={"reasoning_effort": "max"}, request_effort=None)) == "max"
