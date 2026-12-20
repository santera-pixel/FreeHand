"""Agent-aware reasoning effort: `auto` starts at low, the agent raises it with `freehand effort LEVEL` for the
rest of this user request, and `freehand effort auto` or a new user message returns to low."""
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


def _agent(directory, effort="auto"):
    a = object.__new__(runtime_agent.Agent)     # only the fields resolve_effort reads
    a.h = directory
    a.cfg = {"reasoning_effort": effort}
    a.request_effort = None
    a.auto_effort = None
    return a


def test_auto_stays_where_low_is_offered_and_is_offered_there(tmp_path):
    assert session.fit_effort("auto", ["low", "medium", "high", "max"]) == "auto"
    assert session.fit_effort("auto", ["none", "high"]) == "high"           # auto starts at low: not for this model
    unknown = {"api_base": "https://example.invalid/v1", "model": "no-such-model"}
    assert session.effort_offered(unknown) == ["low", "medium", "high", "xhigh", "max", "auto"]
    assert session.fit_effort("high", ["low", "high"]) == "high"           # fixed levels are untouched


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
    assert a.resolve_effort() == "low"                      # auto starts at low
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


def test_provider_sends_the_resolved_level_never_auto():
    dummy = SimpleNamespace(cfg={"reasoning_effort": "auto"}, request_effort="high")
    assert providers._effort(dummy) == "high"
    dummy.request_effort = None
    assert providers._effort(dummy) == "low"                # auto without a resolution never reaches a provider
    assert providers._effort(SimpleNamespace(cfg={"reasoning_effort": "max"}, request_effort=None)) == "max"


def test_effort_note_names_the_command_and_only_auto_gets_it(monkeypatch):
    assert "effort" in runtime_agent.effort_note()
    a = object.__new__(runtime_agent.Agent)
    a.cfg = {"reasoning_effort": "auto"}
    assert a.cfg["reasoning_effort"] == "auto" and "agent-aware" in runtime_agent.effort_note()
