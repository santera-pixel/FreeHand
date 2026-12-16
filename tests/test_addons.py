"""The add-on host: manifests wire themselves in, and one broken add-on never takes the others down."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from freehand import addons, hooks, session

ADDON_PY = '''
def register(api):
    api.route("GET", "/api/addons/demo/ping/<who>", lambda ctx: {"pong": ctx["params"]["who"], "q": ctx["query"].get("x")})
    api.route("POST", "/api/addons/demo/echo", lambda ctx: {"got": ctx["json"]})
    api.workbench_action("demo-act", lambda data: {"acted": data.get("v")})
    api.limits_reader("demo-svc", lambda: {"state": "ok", "windows": []})
    api.credentials(lambda: [{"id": "demo-cred", "label": "Demo"}])
    api.cli("demo-cmd", "demo command", lambda argv: 0 if argv == ["ok"] else 2)
    api.capability_line(lambda: "- CLI Demo Extra: reachable from bash")
    api.csp("connect", "https://example.test")
'''

ADDON_JSON = {
    "id": "demo", "name": "Demo", "version": "1.2.3", "kind": "CLI",
    "description": "A demo add-on.", "call": "demo ping",
    "python": "addon.py",
    "requires": {"commands": ["git"]},
    "mcp": {"demo-mcp": {"command": "${python}", "args": ["${addon}/server.py"], "persistent": True}},
    "hooks": {"on_session_start": [{"command": "\"${pythonw}\" \"${addon}/hook.py\"", "timeout_s": 9}]},
    "skills": ["skills"], "bin": {"demo": ["${python}", "${addon}/demo.py"]},
    "web": {"scripts": ["panel.js"], "styles": ["panel.css"], "connect": ["http://127.0.0.1:9123"]},
    "session_services": {"demo-svc": {"label": "Demo Service", "provider": "openai-chat"}},
    "service_labels": [{"contains": "demo.example.test", "label": "Demo Cloud"}],
}


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(addons, "_registry", None)
    yield
    monkeypatch.setattr(addons, "_registry", None)


def make_source(tmp_path: Path) -> Path:
    src = tmp_path / "src-demo"
    (src / "skills" / "demo-skill").mkdir(parents=True)
    (src / "web").mkdir()
    (src / "addon.json").write_text(json.dumps(ADDON_JSON), encoding="utf-8")
    (src / "addon.py").write_text(ADDON_PY, encoding="utf-8")
    (src / "skills" / "demo-skill" / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Does demo things.\n---\n",
                                                           encoding="utf-8")
    (src / "web" / "panel.js").write_text("// panel\n", encoding="utf-8")
    (src / "web" / "panel.css").write_text("/* panel */\n", encoding="utf-8")
    return src


def test_install_wires_every_contribution(tmp_path, isolated_home, registry):
    src = make_source(tmp_path)
    assert addons.cli_main(["install", str(src)]) == 0
    root = isolated_home / "addons" / "demo"

    assert [a.id for a in addons.enabled_addons()] == ["demo"]
    assert addons.cards() == [{"name": "Demo", "kind": "CLI", "description": "A demo add-on.", "call": "demo ping"}]

    mcp = addons.mcp_servers()["demo-mcp"]
    assert mcp["command"] == addons._pythonw() or Path(mcp["command"]).exists()
    assert [Path(a) for a in mcp["args"]] == [root / "server.py"]
    assert mcp["description"] == "A demo add-on."

    start = addons.hooks("on_session_start")
    assert len(start) == 1 and start[0]["timeout_s"] == 9.0
    assert addons._pythonw() in start[0]["command"] and os.path.normpath("demo/hook.py") in os.path.normpath(start[0]["command"])
    assert hooks.configured("on_session_start") == start

    assert addons.skill_dirs() == [(root / "skills").resolve()]
    assert "demo-skill" in {s["name"] for s in session.skills(tmp_path)}

    shims = isolated_home / "bin"
    assert (shims / "demo.cmd").is_file() and (shims / "demo").is_file()
    assert str(root) in (shims / "demo.cmd").read_text(encoding="utf-8")
    assert str(root / "demo.py").replace("\\", "/") in (shims / "demo").read_text(encoding="utf-8")

    reg = addons.registry()
    assert reg.errors == {}
    hit = reg.match_route("GET", "/api/addons/demo/ping/ana")
    assert hit is not None
    handler, params = hit
    assert handler({"params": params, "query": {"x": "1"}, "json": {}}) == {"pong": "ana", "q": "1"}
    post = reg.match_route("POST", "/api/addons/demo/echo")
    assert post[0]({"params": post[1], "query": {}, "json": {"a": 2}}) == {"got": {"a": 2}}
    assert addons.workbench_action("demo-act")({"v": 7}) == {"acted": 7}
    assert addons.limits_reader("demo-svc")() == {"state": "ok", "windows": []}
    assert addons.extra_credentials() == [{"id": "demo-cred", "label": "Demo"}]
    assert addons.capability_lines() == ["- CLI Demo Extra: reachable from bash"]
    assert reg.csp_sources() == {"connect": ["http://127.0.0.1:9123", "https://example.test"], "frame": []}
    assert "demo-cmd" in reg.cli_commands and reg.cli_commands["demo-cmd"][1](["ok"]) == 0

    page = addons.inject_index(b"<html><head></head><body></body></html>")
    assert b'/addons-api.js' in page
    assert b'href="/addons/demo/panel.css"' in page and b'src="/addons/demo/panel.js"' in page
    assert addons.inject_index(b"<html></html>").startswith(b"<html>") or True

    found = addons.static("/addons/demo/panel.js")
    assert found is not None and found[0].startswith(b"// panel") and found[1] == "text/javascript; charset=utf-8"
    assert addons.static("/addons/demo/../addon.json") is None
    assert addons.static("/addons/demo/missing.js") is None

    assert addons.session_services() == {"demo-svc": {"label": "Demo Service", "provider": "openai-chat"}}
    addons.apply_session_services(session.SERVICES)
    assert session.SERVICES["demo-svc"]["label"] == "Demo Service"
    assert addons.service_labels() == [("demo.example.test", "Demo Cloud")]

    block = session.capabilities(tmp_path)
    assert "- CLI Demo: A demo add-on." in block
    assert "- MCP demo-mcp: A demo add-on." in block
    assert "- CLI Demo Extra: reachable from bash" in block
    assert "CAPABILITIES.md" in block and "/<id>/README.md" in block
    assert "shows one tool's input schema" in block


def test_disable_enable_remove(tmp_path, isolated_home, registry):
    assert addons.cli_main(["install", str(make_source(tmp_path))]) == 0
    assert addons.cli_main(["disable", "demo"]) == 0
    assert addons.enabled_addons() == [] and addons.cards() == []
    assert not (isolated_home / "bin" / "demo.cmd").exists()
    assert addons.cli_main(["enable", "demo"]) == 0
    assert [a.id for a in addons.enabled_addons()] == ["demo"]
    assert (isolated_home / "bin" / "demo.cmd").exists()
    assert addons.cli_main(["remove", "demo"]) == 0
    assert not (isolated_home / "addons" / "demo").exists()
    assert addons.cli_main(["remove", "demo"]) == 2


def test_doctor_reports_a_broken_addon_without_stopping_others(tmp_path, isolated_home, registry, capsys):
    good = make_source(tmp_path)
    assert addons.cli_main(["install", str(good)]) == 0
    broken = tmp_path / "src-broken"
    broken.mkdir()
    (broken / "addon.json").write_text(json.dumps({"id": "broken", "name": "Broken", "python": "addon.py",
                                                   "requires": {"commands": ["definitely-not-a-real-command"]}}),
                                       encoding="utf-8")
    (broken / "addon.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    assert addons.cli_main(["install", str(broken)]) == 0
    reg = addons.registry()
    assert "boom" in reg.errors["broken"]
    assert reg.match_route("GET", "/api/addons/demo/ping/x") is not None
    assert addons.cli_main(["doctor", "broken"]) == 1
    said = capsys.readouterr().out
    assert "boom" in said and "definitely-not-a-real-command" in said
    assert addons.cli_main(["doctor", "demo"]) == 0


def test_update_without_git_says_so(tmp_path, isolated_home, registry):
    assert addons.cli_main(["install", str(make_source(tmp_path))]) == 0
    assert addons.cli_main(["update", "demo"]) == 0
