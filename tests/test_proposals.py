import pytest

from rebal import proposals
from rebal.engine import propose


def _submit(conn, hid):
    out = proposals.save_proposal(hid, propose(hid)["engine"]["proposed_trades"], "rationale here", conn=conn)
    proposals.submit_for_approval(out["proposal_id"], conn=conn)
    return out["proposal_id"]


def test_copilot_cannot_approve(conn):
    pid = _submit(conn, "H-101")
    for who in (proposals.AGENT_ACTOR, "Claude"):
        with pytest.raises(PermissionError):
            proposals.record_decision(pid, "approve", who, "looks fine to me", conn=conn)
    with pytest.raises(ValueError):
        proposals.record_decision(pid, "approve", "Dana Whitfield", "ok", conn=conn)


def test_simple_approval_stages_orders(conn):
    pid = _submit(conn, "H-101")
    out = proposals.record_decision(pid, "approve", "Dana Whitfield", "No tax, fixes drift", conn=conn)
    assert out["status"] == "approved" and out["orders_staged"] == 4
    assert len(proposals.get_proposal(pid, conn=conn)["orders"]) == 4


def test_consent_and_principal(conn):
    pid = _submit(conn, "H-105")
    with pytest.raises(PermissionError, match="client agreed"):
        proposals.record_decision(pid, "approve", "Dana Whitfield", "within the IPS budget", conn=conn)
    out = proposals.record_decision(pid, "approve", "Dana Whitfield", "within the IPS budget",
                                    client_consent="Phone call 16 Dec, 10:20", conn=conn)
    assert out["status"] == "pending_principal"
    with pytest.raises(PermissionError):
        proposals.record_decision(pid, "approve", "Marcus Bell", "second approval here", conn=conn)
    assert proposals.record_decision(pid, "approve", "Elena Ruiz", "concentration falls", conn=conn)["status"] == "approved"


def test_principal_cannot_approve_twice(conn, monkeypatch):
    pid = _submit(conn, "H-105")
    proposals.record_decision(pid, "approve", "Elena Ruiz", "within the IPS budget", client_consent="Email 16 Dec", conn=conn)
    with pytest.raises(PermissionError, match="different person"):
        proposals.record_decision(pid, "approve", "Elena Ruiz", "and again from me", conn=conn)


def test_reject_request_changes_and_supersede(conn):
    pid = _submit(conn, "H-107")
    assert proposals.record_decision(pid, "request_changes", "Dana Whitfield", "Ask client about munis", conn=conn)["status"] == "changes_requested"
    first = _submit(conn, "H-102")
    second = proposals.save_proposal("H-102", [], "nothing after all", conn=conn)["proposal_id"]
    assert proposals.get_proposal(first, conn=conn)["status"] == "superseded" and second.endswith("-2")
    with pytest.raises(ValueError):
        proposals.save_proposal("H-107", [{"account_id": "H107-TAX", "ticker": "BLTN", "action": "sell", "shares": 1}],
                                "should fail", conn=conn)
