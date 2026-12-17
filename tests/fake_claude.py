"""A scripted stand-in for the Anthropic client, so the agent loop and chat page run without an API key."""
from types import SimpleNamespace as NS

TRADES = [{"account_id": "H101-IRA", "ticker": "ULCX", "action": "sell", "shares": 368},
          {"account_id": "H101-IRA", "ticker": "AGGX", "action": "buy", "shares": 2031}]


class _Stream:
    def __init__(self, msg):
        self.msg = msg
        self.text_stream = [b.text for b in msg.content if b.type == "text"]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeClient:
    """Rebalances H-101: reads the policy, runs the engine, saves a proposal, submits it, then answers in text."""

    SCRIPT = [
        [NS(type="text", text="Checking the Hartleys. "),
         NS(type="tool_use", id="t1", name="get_household", input={"household_id": "H-101"}),
         NS(type="tool_use", id="t2", name="propose_rebalance", input={"household_id": "H-101"})],
        [NS(type="tool_use", id="t3", name="save_proposal",
            input={"household_id": "H-101", "trades": TRADES, "rationale": "Equities ran up; fix it in the IRA.",
                   "client_summary": "We move some stock gains into bonds inside your IRA, at no tax.",
                   "open_items": ["Confirm cash needs for 2027"]})],
        [NS(type="tool_use", id="t4", name="submit_for_approval", input={"proposal_id": "PRP-H101-1"})],
        [NS(type="text", text="PRP-H101-1 is with the advisor. Estimated tax: $0.")],
    ]

    def __init__(self):
        self.requests = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        step = self.SCRIPT[(len(self.requests) - 1) % len(self.SCRIPT)]
        last = step is self.SCRIPT[-1]
        return _Stream(NS(stop_reason="end_turn" if last else "tool_use", content=step))
