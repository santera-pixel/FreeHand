"""The memory panel's backend: q is another program in the person's home, so every failure is data, not an error."""
from __future__ import annotations

import pytest

from freehand import memory


@pytest.fixture(autouse=True)
def clear_caches():
    memory._cache.clear()
    memory._jobs.clear()
    yield
    memory._cache.clear()
    memory._jobs.clear()


def fake_q(tmp_path, body):
    script = tmp_path / "q.py"
    script.write_text(body, encoding="utf-8")
    return script


def test_panel_without_q_is_an_install_hint_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "q_script", lambda: None)
    monkeypatch.setattr("shutil.which", lambda name: None)
    data = memory.panel(tmp_path)
    assert data["installed"] is False and "q is not installed" in data["reason"]


def test_panel_reads_the_json_q_prints(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "q_script", lambda: fake_q(tmp_path, 'import json; print(json.dumps({"facts": 2}))\n'))
    data = memory.panel(tmp_path)
    assert data["installed"] is True and data["facts"] == 2 and data["indexing"] is False


def test_panel_survives_q_printing_nonsense(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "q_script", lambda: fake_q(tmp_path, 'print("oops")\n'))
    data = memory.panel(tmp_path)
    assert data["installed"] is True and data["error"] == "q returned no JSON"


def test_start_index_without_q_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "q_script", lambda: None)
    assert memory.start_index(tmp_path) == {"started": False, "reason": "q is not installed"}


def test_start_index_runs_init_once_and_reports_indexing(tmp_path, monkeypatch):
    log = tmp_path / "calls.txt"
    body_lines = ["import sys", "open(%r, 'a').write(sys.argv[1])" % str(log)]
    body = chr(10).join(body_lines) + chr(10)
    monkeypatch.setattr(memory, "q_script", lambda: fake_q(tmp_path, body))
    assert memory.start_index(tmp_path)["started"] is True
    assert memory.indexing(tmp_path) is True
    assert memory.start_index(tmp_path)["reason"] == "already indexing"
    assert log.read_text(encoding="utf-8") == "init"

