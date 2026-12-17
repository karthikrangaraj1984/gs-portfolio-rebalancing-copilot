from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")
HOUSEHOLDS = [f"H-10{i}" for i in range(1, 9)]


@pytest.mark.parametrize("page", ["Book", "Approvals", "Audit trail"])
def test_pages_render(page):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = page
    at.run()
    assert not at.exception, at.exception


@pytest.mark.parametrize("hid", HOUSEHOLDS)
def test_every_household(hid):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = "Household"
    at.session_state["hh"] = hid
    at.run()
    assert not at.exception, at.exception


def test_save_then_approve_in_ui():
    from rebal import proposals
    proposals.reset()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = "Household"
    at.session_state["hh"] = "H-104"
    at.run()
    next(b for b in at.button if b.label.startswith("Save and submit")).click().run()
    assert not at.exception
    at.session_state["page"] = "Approvals"
    at.run()
    at.text_input(key="reviewer").input("Marcus Bell").run()
    at.text_area[0].input("Invests the bonus at target, no sales.").run()
    next(b for b in at.button if b.label == "Record decision").click().run()
    assert not at.exception
    assert any("Approved" in s.value for s in at.success)


def test_chat_with_scripted_claude(monkeypatch):
    from rebal import proposals
    proposals.reset()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = "Ask the copilot"
    at.session_state["pending_question"] = "Rebalance H-101"
    import rebal.agent
    from tests.fake_claude import FakeClient
    monkeypatch.setattr(rebal.agent, "make_client", lambda: FakeClient())
    at.run()
    assert not at.exception, at.exception
    transcript = at.session_state["transcript"]
    assert transcript[-1]["role"] == "assistant" and len(transcript[-1]["tools"]) == 4
