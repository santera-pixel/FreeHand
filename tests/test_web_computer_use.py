"""The Computer use switch lives under Settings -> General -> Conversation and drives the real CUA state."""
from __future__ import annotations

import browser_ui as ui
import test_web_timeline as timeline
from freehand.computer_use import state

page = timeline.page
SWITCH = "#dialog .computer-use-setting .switch"


def test_computer_use_toggle_is_in_general_conversation_and_drives_the_state(page):
    page.eval("void openSettings('defaults')")
    page.wait_for(f"Boolean(document.querySelector('{SWITCH}'))")
    assert "Conversation" in page.eval("document.querySelector('#dialog .pane').textContent")
    assert page.eval(f"document.querySelector('{SWITCH}').getAttribute('aria-checked') === 'false'")
    ui.click(page, SWITCH)
    page.wait_for("Boolean(document.querySelector('dialog.stacked[open]'))")
    ui.click(page, "dialog.stacked[open] button.btn.ink")
    page.wait_for(f"document.querySelector('{SWITCH}')?.getAttribute('aria-checked') === 'true'")
    assert state.enabled() and state.skill_path().is_file()
    ui.click(page, SWITCH)
    page.wait_for(f"document.querySelector('{SWITCH}')?.getAttribute('aria-checked') === 'false'")
    assert not state.enabled() and not state.skill_path().exists()
