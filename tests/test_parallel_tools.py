"""Parallel bash execution: calls from one model turn run at once, commit in call order, and failures or interrupts
never leave sibling processes running."""
from __future__ import annotations

import json
import os
import signal
import threading
import time

import pytest

from fakes import (FakeResponses, call, load_runtime, make_session, meta, pid_alive, py_cmd, say, transcript)
from freehand import export


def handshake_cmd(name: str, peers: list[str], timeout: float = 3.0) -> str:
    """Wait until every peer has started; sequential execution fails, concurrent execution passes."""
    code = (
        "import pathlib, time\n"
        "p = pathlib.Path('.')\n"
        f"p.joinpath('{name}.start').write_text('1')\n"
        "t = time.time()\n"
        f"while not all(p.joinpath(x + '.start').exists() for x in {list(peers)!r}):\n"
        f"    assert time.time() - t < {timeout}, '{name} waited too long'\n"
        "    time.sleep(0.02)\n"
        f"print('ok-{name}')\n"
    )
    return py_cmd(code)


def outputs(h):
    return [i["output"] for i in transcript(h) if i.get("type") == "function_call_output"]


def test_batched_bash_calls_run_at_the_same_time_and_commit_in_order(tmp_path):
    names = ["one", "two", "three"]
    cmds = [handshake_cmd(n, names) for n in names]
    srv = FakeResponses([[call("bash", k, command=cmd) for k, cmd in enumerate(cmds, 1)], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        assert agent.submit("run all") == ("replied", "done")
    finally:
        srv.close()
    outs = outputs(h)
    assert [o.splitlines()[0] for o in outs] == ["ok-one", "ok-two", "ok-three"], outs
    assert all("[exit 0" in o for o in outs), outs
    m = meta(h)
    assert m["bash_calls"] == 3 and m["tool_calls"] == 3


def test_a_failed_call_does_not_stop_siblings_and_journal_replays_in_order(tmp_path):
    slow = py_cmd("import time; time.sleep(0.25); print('first')")
    failing = py_cmd("import sys; print('second-fail'); sys.exit(3)")
    fast = py_cmd("print('third')")
    srv = FakeResponses([[call("bash", 1, command=slow), call("bash", 2, command=failing),
                          call("bash", 3, command=fast)], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    outs = outputs(h)
    assert "first" in outs[0] and "[exit 0" in outs[0]
    assert "second-fail" in outs[1] and "[exit 3" in outs[1]
    assert "third" in outs[2] and "[exit 0" in outs[2]
    assert meta(h)["bash_calls"] == 3 and meta(h)["tool_calls"] == 3
    events = [json.loads(line) for line in (h / "log" / "journal.jsonl").read_text(encoding="utf-8").splitlines()]
    calls = [e for e in events if e["kind"] == "tool_call"]
    results = [e for e in events if e["kind"] == "tool_result"]
    assert [e["exit_code"] for e in results] == [0, 3, 0], results
    assert events.index(calls[-1]) < events.index(results[0]), "results must be journaled after the whole batch"
    timeline = [e for e in export.timeline(h) if e["kind"] == "bash"]
    assert [e["result"]["exit_code"] for e in timeline] == [0, 3, 0], timeline
    assert [e["args"]["command"] for e in timeline] == [slow, failing, fast]


def test_one_setup_exception_is_that_calls_error_and_siblings_still_run(tmp_path):
    srv = FakeResponses([[call("bash", 1, command="echo ok1"), call("bash", 2, command="echo boom"),
                          call("bash", 3, command="echo ok3")], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()

        def pre(cmd):
            if "boom" in cmd:
                raise RuntimeError("hook exploded")
            return None

        agent.pre_bash_hook = pre
        assert agent.submit("go") == ("replied", "done")
    finally:
        srv.close()
    outs = outputs(h)
    assert "ok1" in outs[0] and "[exit 0" in outs[0]
    assert outs[1] == "bash: the tool call failed (RuntimeError: hook exploded)"
    assert "ok3" in outs[2] and "[exit 0" in outs[2]
    assert meta(h)["bash_calls"] == 2
    events = [json.loads(line) for line in (h / "log" / "journal.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(e["kind"] == "tool_error" and "hook exploded" in e["error"] for e in events)


def test_a_per_call_timeout_does_not_wait_for_or_kill_a_sibling(tmp_path):
    slow = py_cmd("import time; time.sleep(30); print('late')")
    quick = py_cmd("print('quick')")
    srv = FakeResponses([[call("bash", 1, command=slow, timeout_s=1), call("bash", 2, command=quick)], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        t0 = time.monotonic()
        assert agent.submit("go") == ("replied", "done")
        elapsed = time.monotonic() - t0
    finally:
        srv.close()
    outs = outputs(h)
    assert "[killed after 1s timeout]" in outs[0] and "late" not in outs[0]
    assert "quick" in outs[1] and "[exit 0" in outs[1]
    assert elapsed < 5, elapsed
    assert meta(h)["bash_calls"] == 2


def test_ctrl_c_during_a_batch_kills_every_registered_process_and_keeps_session_valid(tmp_path):
    c1 = py_cmd("import os, time; open('pid1','w').write(str(os.getpid())); time.sleep(30)")
    c2 = py_cmd("import os, time; open('pid2','w').write(str(os.getpid())); time.sleep(30)")
    srv = FakeResponses([[call("bash", 1, command=c1), call("bash", 2, command=c2)], [say("ok")]])
    work = tmp_path / "work"

    def send_sigint_when_both_started():
        deadline = time.time() + 12
        while time.time() < deadline:
            if (work / "pid1").is_file() and (work / "pid2").is_file():
                break
            time.sleep(0.05)
        if os.name == "nt":
            signal.raise_signal(signal.SIGINT)
        else:
            os.kill(os.getpid(), signal.SIGINT)

    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        timer = threading.Timer(0.01, send_sigint_when_both_started)
        timer.daemon = True
        timer.start()
        with pytest.raises(KeyboardInterrupt):
            agent.submit("sleep")
        agent.interrupted()
        assert agent.submit("never mind") == ("replied", "ok")
    finally:
        srv.close()
    time.sleep(0.3)
    for name in ("pid1", "pid2"):
        assert not pid_alive(int((work / name).read_text())), f"{name} survived the interrupt"
    sent = srv.requests[1]["input"]
    calls = {i["call_id"] for i in sent if i.get("type") == "function_call"}
    outs = {i["call_id"]: i["output"] for i in sent if i.get("type") == "function_call_output"}
    assert calls == set(outs)
    assert "interrupted by the user" in outs["call_bash_1"] and "interrupted by the user" in outs["call_bash_2"]


def test_observer_gets_call_ids_output_paths_and_all_starts_before_ends(tmp_path):
    cmds = [py_cmd("print('one')"), py_cmd("print('two')"), py_cmd("print('three')")]
    srv = FakeResponses([[call("bash", k, command=cmd) for k, cmd in enumerate(cmds, 1)], [say("done")]])
    seen = []

    def observer(kind, data):
        if kind in ("tool_start", "tool_end"):
            seen.append((kind, data))

    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        agent.observer = observer
        assert agent.submit("go") == ("replied", "done")
    finally:
        srv.close()
    starts = [d for k, d in seen if k == "tool_start"]
    ends = [d for k, d in seen if k == "tool_end"]
    assert [d["call_id"] for d in starts] == ["call_bash_1", "call_bash_2", "call_bash_3"]
    assert [d["index"] for d in starts] == [1, 2, 3]
    assert [os.path.basename(d["output"]) for d in starts] == ["t001_c1.txt", "t001_c2.txt", "t001_c3.txt"]
    assert [d["call_id"] for d in ends] == ["call_bash_1", "call_bash_2", "call_bash_3"]
    assert [d["index"] for d in ends] == [1, 2, 3]
    kinds = [k for k, _ in seen]
    assert kinds == ["tool_start", "tool_start", "tool_start", "tool_end", "tool_end", "tool_end"]


def test_parallel_execution_false_keeps_the_sequential_tool_path(tmp_path):
    srv = FakeResponses([[call("bash", 1, command="echo a"), call("bash", 2, command="echo b")], [say("ok")]])
    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        agent.cfg["parallel_execution"] = False
        active, peak, order = [0], [0], []

        def fake_tool(args, k):
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            order.append(k)
            time.sleep(0.15)
            active[0] -= 1
            return f"patched {k}"

        agent.tool_bash = fake_tool
        assert agent.submit("go") == ("replied", "ok")
    finally:
        srv.close()
    assert order == [1, 2] and peak[0] == 1
    assert outputs(h) == ["patched 1", "patched 2"]


def test_batch_waits_for_the_tools_gate_before_starting_any_command(tmp_path):
    c1 = py_cmd("import pathlib; pathlib.Path('ran1').write_text('1')")
    c2 = py_cmd("import pathlib; pathlib.Path('ran2').write_text('1')")
    srv = FakeResponses([[call("bash", 1, command=c1), call("bash", 2, command=c2)], [say("done")]])
    work = tmp_path / "work"
    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        gate = threading.Event()
        agent.tools_gate = gate
        result = []
        t = threading.Thread(target=lambda: result.append(agent.submit("go")))
        t.start()
        time.sleep(0.3)
        assert not (work / "ran1").exists() and not (work / "ran2").exists()
        gate.set()
        t.join(timeout=10)
        assert result == [("replied", "done")]
    finally:
        srv.close()
    assert (work / "ran1").exists() and (work / "ran2").exists()


def test_max_parallel_bash_calls_caps_concurrent_commands(tmp_path):
    names = ["a", "b"]
    cmds = [handshake_cmd(n, names, timeout=0.6) for n in names]
    srv = FakeResponses([[call("bash", 1, command=cmds[0]), call("bash", 2, command=cmds[1])], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        agent = load_runtime(h).Agent(h)
        agent.start()
        agent.cfg["max_parallel_bash_calls"] = 1
        t0 = time.monotonic()
        assert agent.submit("go") == ("replied", "done")
        elapsed = time.monotonic() - t0
    finally:
        srv.close()
    outs = outputs(h)
    assert "ok-a" not in outs[0] and "[exit 1" in outs[0], outs
    assert elapsed >= 0.55, elapsed        # the first command spent its 0.6s wait before the second could start


def test_acp_routes_parallel_tool_updates_by_call_id():
    from freehand import acp

    conv = object.__new__(acp.Conversation)
    conv.lock = threading.RLock()
    conv.active = True
    conv.tool = None
    conv.output = ""
    conv.tools = {}
    conv.ctl = type("Ctl", (), {"dir": type("Dir", (), {"name": "s1"})()})()
    sent = []
    conv.write = lambda message: sent.append(message)
    conv.event({"type": "tool_start", "name": "bash", "args": {"command": "one"}, "call_id": "c1", "index": 1})
    conv.event({"type": "tool_start", "name": "bash", "args": {"command": "two"}, "call_id": "c2", "index": 2})
    conv.event({"type": "tool_output", "delta": "out-one", "call_id": "c1"})
    conv.event({"type": "tool_output", "delta": "out-two", "call_id": "c2"})
    conv.event({"type": "tool_end", "output": "done-one", "ok": True, "call_id": "c1"})
    updates = [m["params"]["update"] for m in sent]
    starts = [u for u in updates if u["sessionUpdate"] == "tool_call"]
    assert len(starts) == 2 and starts[0]["toolCallId"] != starts[1]["toolCallId"]
    one, two = starts[0]["toolCallId"], starts[1]["toolCallId"]
    live = [u for u in updates if u["sessionUpdate"] == "tool_call_update"]
    assert any(u["toolCallId"] == one and u["content"][0]["content"]["text"] == "out-one" for u in live)
    assert any(u["toolCallId"] == two and u["content"][0]["content"]["text"] == "out-two" for u in live)
    done = [u for u in live if u["status"] == "completed"]
    assert [(u["toolCallId"], u["content"][0]["content"]["text"]) for u in done] == [(one, "done-one")]
    conv.event({"type": "tool_end", "output": "done-two", "ok": True, "call_id": "c2"})
    updates = [m["params"]["update"] for m in sent]
    done = [u for u in updates if u["sessionUpdate"] == "tool_call_update" and u["status"] == "completed"]
    assert [(u["toolCallId"], u["content"][0]["content"]["text"]) for u in done] == [
        (one, "done-one"), (two, "done-two")]
    assert conv.tool is None and conv.tools == {}


def test_an_unknown_tool_in_a_parallel_batch_is_not_run_as_bash(tmp_path):
    srv = FakeResponses([[call("bash", 1, command="echo one"), call("other", 2, x="y"),
                          call("bash", 3, command="echo three")], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    outs = outputs(h)
    assert "one" in outs[0] and "[exit 0" in outs[0]
    assert outs[1] == "unknown tool other"
    assert "three" in outs[2] and "[exit 0" in outs[2]
    assert meta(h)["bash_calls"] == 2 and meta(h)["tool_calls"] == 3
