import json

from rebal import agent, proposals
from rebal.agent import RebalTools, TOOL_SPECS, stream_turn
from tests.fake_claude import FakeClient


def test_every_tool_runs(conn):
    tools = RebalTools(conn)
    args = {"save_proposal": {"household_id": "H-101", "rationale": "r",
                              "trades": [{"account_id": "H101-IRA", "ticker": "ULCX", "action": "sell", "shares": 10}]},
            "submit_for_approval": {"proposal_id": "PRP-H101-1"}, "get_proposal": {"proposal_id": "PRP-H101-1"},
            "check_wash_sale": {"household_id": "H-102", "ticker": "EMKX"},
            "evaluate_trades": {"household_id": "H-108", "trades": [{"account_id": "H108-TAX", "ticker": "USCX",
                                                                     "action": "sell", "shares": 50}]}}
    for spec in TOOL_SPECS:
        a = args.get(spec["name"], {"household_id": "H-102"} if "household_id" in spec["input_schema"]["required"] else {})
        out = json.loads(tools.call(spec["name"], a))
        assert not (isinstance(out, dict) and "error" in out), (spec["name"], out)
    assert "error" in json.loads(tools.call("get_household", {"household_id": "H-999"}))
    ws = json.loads(tools.call("check_wash_sale", {"household_id": "H-102", "ticker": "EMKX"}))
    assert not ws["safe_to_sell_at_a_loss"] and ws["replacement"] == "EMKB"


def test_no_approval_or_order_tool():
    names = {t["name"] for t in TOOL_SPECS}
    assert not any(w in n for n in names for w in ("approve", "decide", "decision", "execute", "order", "place"))


def test_loop_with_scripted_claude(conn):
    client, messages = FakeClient(), [{"role": "user", "content": "Rebalance H-101"}]
    events = list(stream_turn(client, RebalTools(conn), messages))
    assert [e["name"] for e in events if e["type"] == "tool"] == ["get_household", "propose_rebalance",
                                                                  "save_proposal", "submit_for_approval"]
    assert events[-1]["type"] == "text"
    assert client.requests[0]["model"] == agent.DEFAULT_MODEL
    assert proposals.get_proposal("PRP-H101-1", conn=conn)["status"] == "pending_approval"
