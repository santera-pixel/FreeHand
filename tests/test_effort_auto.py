"""Agent-aware reasoning effort: `auto` starts at the auto floor (medium, or the lowest level the model takes at or
above it), the first call of a substantial user request opens one rung higher, a failed command raises the next call
(high from a medium base, one rung at a time from a `low` floor), the agent raises it with `freehand effort LEVEL`
for the rest of this user request (lower levels included; `auto` returns to the base), and the mode is announced in a tail message (never the
system prompt, so switching keeps the cached prefix)."""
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
    a.effort_source = None
    a.meta = {}
    a.notes = []
    a._request_calls = 0
    a._opening_effort = False
    return a


def test_auto_is_offered_for_any_reasoning_model_and_starts_at_medium_or_above():
    assert session.offered_base(["low", "medium", "high", "xhigh", "max"]) == "medium"
    assert session.offered_base(["low", "high", "max"]) == "high"
    assert session.offered_base(["none", "high"]) == "high"
    assert session.offered_base(["low"]) == "low"               # a model with nothing higher still gets auto
    assert session.offered_base(["none"]) is None
    assert session.auto_options(["none", "high"]) == {"effort_auto_base": "high",
                                                       "effort_auto_levels": ["none", "high"]}
    unknown = {"api_base": "https://example.invalid/v1", "model": "no-such-model"}
    assert session.effort_offered(unknown) == ["low", "medium", "high", "xhigh", "max", "auto"]
    assert session.fit_effort("auto", ["none", "high"]) == "auto"
    assert session.fit_effort("auto", ["none"]) == "none"              # no reasoning level offered: thinking off
    assert session.fit_effort("high", ["low", "high"]) == "high"       # fixed levels are untouched


def test_effort_base_never_starts_below_the_floor():
    assert runtime_agent.effort_base({}) == "medium"
    assert runtime_agent.effort_base({"effort_auto_base": "low",
                                      "effort_auto_levels": ["low", "medium", "high"]}) == "medium"
    assert runtime_agent.effort_base({"effort_auto_base": "high"}) == "high"
    assert runtime_agent.effort_base({"effort_auto_floor": "low", "effort_auto_base": "low"}) == "low"
    assert runtime_agent.effort_base({"effort_auto_floor": "low"}) == "low"
    assert runtime_agent.effort_base({"effort_auto_levels": ["none", "low"]}) == "low"
    assert runtime_agent.effort_base({"effort_auto_floor": "high",
                                      "effort_auto_levels": ["low", "medium", "high"]}) == "high"


def test_cli_effort_takes_any_offered_level(tmp_path, monkeypatch, capsys):
    d = _session_dir(tmp_path)
    monkeypatch.setenv("FREEHAND_SESSION", str(d))
    assert cli.cmd_effort(argparse.Namespace(level="low", session=None)) == 0     # below the base is still offered
    assert (d / "effort.request").read_text(encoding="utf-8") == "low"
    assert cli.cmd_effort(argparse.Namespace(level="high", session=None)) == 0
    assert (d / "effort.request").read_text(encoding="utf-8") == "high"
    assert cli.cmd_effort(argparse.Namespace(level="auto", session=None)) == 0
    assert (d / "effort.request").read_text(encoding="utf-8") == "auto"
    assert "(back to medium)" in capsys.readouterr().out
    assert cli.cmd_effort(argparse.Namespace(level="huge", session=None)) == 2

    fixed = _session_dir(tmp_path / "fixed", effort="max")
    assert cli.cmd_effort(argparse.Namespace(level="high", session=str(fixed))) == 1
    assert not (fixed / "effort.request").exists()


def test_resolve_effort_is_sticky_until_reset_and_can_drop_below_the_base(tmp_path):
    d = _session_dir(tmp_path)
    a = _agent(d)
    assert a.resolve_effort() == "medium"                   # auto starts at the floor, not at low
    (d / "effort.request").write_text("high", encoding="utf-8")
    assert a.resolve_effort() == "high"                     # picked up before the next call
    assert not (d / "effort.request").exists()              # and consumed
    assert a.resolve_effort() == "high"                     # sticky for the rest of the request
    (d / "effort.request").write_text("max", encoding="utf-8")
    assert a.resolve_effort() == "max"
    (d / "effort.request").write_text("low", encoding="utf-8")
    assert a.resolve_effort() == "low"                      # the agent may ask for less than the base
    assert a.effort_status() == " | effort auto (low, requested)"
    (d / "effort.request").write_text("auto", encoding="utf-8")
    assert a.resolve_effort() == "medium"                   # the agent drops back to the base
    (d / "effort.request").write_text("max", encoding="utf-8")
    assert a.resolve_effort() == "max"
    a.auto_effort = None                                    # what a new user message does
    a.reset_effort_signals()
    assert a.resolve_effort() == "medium"


def test_resolve_effort_is_inactive_for_a_fixed_level(tmp_path):
    a = _agent(_session_dir(tmp_path), effort="max")
    (a.h / "effort.request").write_text("low", encoding="utf-8")
    assert a.resolve_effort() is None
    assert a.request_effort is None


def test_the_first_call_of_a_substantial_request_opens_a_level_above_the_base(tmp_path):
    d = _session_dir(tmp_path)
    a = _agent(d)
    a._opening_effort = True
    assert a.resolve_effort() == "high"                     # the planning call is never made at the floor
    assert a.effort_status() == " | effort auto (high, new request)"
    assert a.resolve_effort() == "medium"                   # the calls after it are back at the base
    a.reset_effort_signals()
    a._opening_effort = True
    a.cfg["effort_opening_raise"] = False
    assert a.resolve_effort() == "medium"                   # can be turned off
    assert runtime_agent.substantial_request("go") is False
    assert runtime_agent.substantial_request("run the tests") is False
    assert runtime_agent.substantial_request("x" * runtime_agent.OPENING_MIN_CHARS) is True
    assert runtime_agent.substantial_request("one\ntwo\nthree") is True


def test_a_failed_command_raises_the_next_call_and_a_repeat_reaches_high(tmp_path):
    levels = ["low", "medium", "high", "xhigh", "max"]
    a = _agent(tmp_path, effort_auto_base="medium", effort_auto_levels=levels)
    assert a.resolve_effort() == "medium"                   # no failures: the base level
    a.meta["bash_fail_streak"] = 1
    assert a.resolve_effort() == "high"                     # one failed turn: high, before the next hypothesis
    a.meta["bash_fail_streak"] = 2
    assert a.resolve_effort() == "high"                     # never above high on its own
    (tmp_path / "effort.request").write_text("max", encoding="utf-8")
    assert a.resolve_effort() == "max"                      # an explicit request wins over the safety rung
    a.auto_effort = None
    a.cfg["effort_auto_base"] = "high"
    a.cfg["effort_auto_levels"] = ["none", "high"]
    a.meta["bash_fail_streak"] = 2
    assert a._safety_effort("high", "high") == "high"       # nothing offered above the base: stays


def test_with_the_low_floor_the_safety_ladder_steps_up_one_rung_at_a_time(tmp_path):
    levels = ["low", "medium", "high"]
    a = _agent(tmp_path, effort_auto_floor="low", effort_auto_base="low", effort_auto_levels=levels)
    assert a.resolve_effort() == "low"
    a.meta["bash_fail_streak"] = 1
    assert a.resolve_effort() == "medium"
    a.meta["bash_fail_streak"] = 2
    assert a.resolve_effort() == "high"
    a.meta["bash_fail_streak"] = 12
    assert a.resolve_effort() == "high"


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
    assert providers._effort(dummy) == "medium"             # auto without a resolution never reaches a provider
    assert providers._effort(SimpleNamespace(cfg={"reasoning_effort": "max"}, request_effort=None)) == "max"


def test_status_line_shows_auto_and_why_the_level_was_chosen(tmp_path):
    a = _agent(tmp_path, effort_auto_base="medium", effort_auto_levels=["low", "medium", "high"])
    assert a.effort_status() == " | effort auto (medium)"
    a.resolve_effort()
    assert a.effort_status() == " | effort auto (medium)"
    (tmp_path / "effort.request").write_text("high", encoding="utf-8")
    a.resolve_effort()
    assert a.effort_status() == " | effort auto (high, requested)"
    a.auto_effort = None
    a.meta["bash_fail_streak"] = 1
    assert a.resolve_effort() == "high"
    assert a.effort_status() == " | effort auto (high, after failures)"
    assert _agent(tmp_path / "fixed", effort="max").effort_status() == ""


def test_effort_label_names_the_level_sent_in_the_journal(tmp_path):
    a = _agent(tmp_path, effort_auto_base="medium")
    assert a.effort_label() == "medium"
    a.request_effort = "high"
    assert a.effort_label() == "high"
    assert _agent(tmp_path / "fixed", effort="max").effort_label() == "max"
    assert _agent(tmp_path / "none", effort="").effort_label() is None


def test_only_failed_turns_count_and_a_clean_turn_resets_the_streak(tmp_path):
    levels = ["low", "medium", "high"]
    a = _agent(tmp_path, effort_auto_base="medium", effort_auto_levels=levels)
    a._note_bash_result("pytest -q", True)                  # one failed command in a turn
    a._commit_bash_turn()
    assert a.meta["bash_fail_streak"] == 1
    assert a.resolve_effort() == "high"                     # a failed turn raises the next call
    a._note_bash_result("ls", False)
    a._note_bash_result("pytest -q", True)                  # one command failed, one succeeded: the turn failed
    a._commit_bash_turn()
    assert a.meta["bash_fail_streak"] == 2
    assert a.resolve_effort() == "high"
    a._note_bash_result("pytest -q", False)                 # the command worked: streak and its count reset
    a._commit_bash_turn()
    assert a.meta["bash_fail_streak"] == 0 and a.meta["bash_failed_cmds"] == {}
    assert a.resolve_effort() == "medium"


def test_the_same_command_failing_again_raises_even_across_clean_turns(tmp_path):
    levels = ["low", "medium", "high"]
    a = _agent(tmp_path, effort_auto_base="medium", effort_auto_levels=levels)
    for _ in range(2):
        a._note_bash_result("python  build.py", True)
        a._commit_bash_turn()
        a._note_bash_result("git status", False)            # a clean turn after it: streak resets, the count stays
        a._commit_bash_turn()
    assert a.meta["bash_fail_streak"] == 0
    assert a.meta["bash_failed_cmds"] == {"python build.py": 2}
    assert a.resolve_effort() == "high"                     # the retry loop is caught
    a.reset_effort_signals()                                # a new user message starts over
    assert a.resolve_effort() == "medium"


def test_the_effort_prompt_is_static_and_names_the_triggers():
    prompt = runtime_agent.effort_prompt()
    assert prompt.startswith(chr(10) * 2 + "## Reasoning effort")
    assert "effort auto (<level>)" in prompt and runtime_agent.effort_command() + " high" in prompt
    assert "fixed" in prompt and "A request needs a plan" in prompt
    assert "fails after a change that should have worked" in prompt and "about to design" in prompt
    assert "harness also raises" in prompt
    reminder = runtime_agent.effort_reminder("medium")
    assert reminder.startswith("[harness] effort auto (medium)") and runtime_agent.effort_command() in reminder
    assert "returns to medium" in reminder and "multi-item" in reminder


def test_submit_opens_a_request_honors_a_lower_request_and_resets_on_the_next_message(tmp_path):
    from fake_providers import FakeChat
    from fakes import load_runtime, make_session
    srv = FakeChat([{"content": "Done."}] * 3)
    try:
        h = make_session(tmp_path, srv.url, provider=providers.CHAT, status_line=False, model="gpt-5-demo",
                         reasoning_effort="auto",
                         effort_auto_base="low", effort_auto_levels=["low", "medium", "high", "xhigh", "max"])
        a = load_runtime(h).Agent(h)
        a.log_to_stderr = False
        a.start()
        a.credentials = lambda force_refresh=False: ("test-key", "api_key")
        assert a.submit("one\ntwo\nthree") == ("replied", "Done.")
        assert a.request_effort == "high"                   # first call of a substantial request opens above medium
        (h / "effort.request").write_text("low", encoding="utf-8")
        assert a.submit("go") == ("replied", "Done.")
        assert a.request_effort == "low"                    # asked for below the base: honored for this request
        assert a.submit("go") == ("replied", "Done.")
        assert a.request_effort == "medium"                 # the next user message is back at the base
    finally:
        srv.close()
    assert [r.get("reasoning_effort") for r in srv.requests] == ["high", "low", "medium"]
    assert "effort auto (medium)" in json.dumps(srv.requests[1])   # the tail reminder goes with each user request
