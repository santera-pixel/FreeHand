"""The General settings toggle backs Computer Use state, not a second copy of the setting."""
from freehand import session
from freehand.computer_use import state

import test_server as api

client = api.client


def test_the_settings_toggle_enables_and_disables_computer_use(client, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEHAND_CUA_DRIVER", "fake")
    monkeypatch.delenv("FREEHAND_SESSION", raising=False)
    assert client.request("/api/settings")[1]["values"]["computer_use"] is False
    status, data = client.request("/api/settings", {"key": "computer_use", "value": True})
    assert status == 200 and data["values"]["computer_use"] is True
    assert state.enabled() and state.skill_path().is_file()
    assert "- Computer use:" in session.capabilities(tmp_path)
    assert "computer_use" not in session.read_settings()
    status, data = client.request("/api/settings", {"key": "computer_use", "value": False})
    assert status == 200 and data["values"]["computer_use"] is False
    assert not state.enabled() and not state.skill_path().exists()
    assert "Computer use" not in session.capabilities(tmp_path)
    status, _data = client.request("/api/settings", {"key": "computer_use", "value": "yes"})
    assert status == 400
