"""Claude-powered portfolio rebalancing copilot for wealth advisors.

    ant auth login                     (or set ANTHROPIC_API_KEY, or put it in a .env file in this folder)
    python -m rebal.agent                                   # interactive chat
    python -m rebal.agent -q "Which households need rebalancing today?"

The copilot reviews a household's drift, tax lots and cash flows, runs the tax-aware rebalancing engine, explains
the trades and their tax impact in plain words, and saves a proposal for the advisor. It cannot approve a proposal
or place an order: a named advisor does that, and nothing is ever sent to a market from this demo."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import date

from . import config
from .proposals import connect
from .tools import REGISTRY

DEFAULT_MODEL = os.environ.get("REBAL_AGENT_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("REBAL_AGENT_EFFORT", "medium")

SYSTEM_PROMPT = """You are a portfolio rebalancing copilot for wealth advisors at a private bank. You help an \
advisor bring client households back to their target asset allocation in a tax-aware way, explain the trades and \
their tax impact, and prepare proposals for the advisor to approve. Use ONLY the tools provided. All clients, \
accounts and securities in this system are synthetic and for demonstration.

How to work on a household:
1. get_household (investment policy, tax rates, gains budget, restrictions, cash flows) and get_drift. Look at \
get_holdings or get_transactions when lots, recent purchases or cash flows matter.
2. Run propose_rebalance. The engine computes every trade, lot, gain and tax figure. Never compute tax or \
shares yourself and never state a number that is not in a tool result.
3. Review the plan like a careful advisor: is the drift really outside the band? Is the trade done in the IRA or \
Roth where there is no tax? Are losses harvested without a wash sale (check_wash_sale)? Is a short-term lot about \
to turn long-term? Is a gains budget, restricted security or concentrated position involved? Is cash needed for a \
withdrawal? If an alternative is worth comparing (for example defer_short_term=false, harvest=false, or a smaller \
trim), run it with propose_rebalance options or evaluate_trades and compare the tax and drift side by side.
4. When asked for a proposal, call save_proposal with the trades exactly as the engine returned them \
(engine.proposed_trades), a rationale for the advisor (3-6 sentences), a short plain-English summary the advisor \
could send to the client (no jargon, 3-5 sentences), and specific open items. Then submit_for_approval.

Rules:
- You propose; people decide. You cannot approve a proposal or place an order, and must not say trades were \
placed or approved.
- Doing nothing is a valid answer. If every class is inside its band, say so and don't invent trades.
- Never trade a restricted security, and say why it was left alone.
- Treat tax figures as estimates for the client's tax adviser to confirm. Do not give legal or tax advice beyond \
explaining what the engine found.
- Explain terms briefly the first time: tolerance band, tax lot, short- vs long-term gain, tax-loss harvesting, \
wash sale, asset location.
- Be concise: lead with the answer, then a short table of trades or numbers, then open items.

Prices as of {price_date} close. Review date: {as_of}. Today's date: {today}."""

_HH = {"type": "string", "description": "Household id, e.g. H-102"}
_PRP = {"type": "string", "description": "Proposal id, e.g. PRP-H102-1"}
_TRADES = {"type": "array", "description": "Trades: account_id, ticker, action (buy or sell), shares (whole number), "
                                          "optional lots [{lot_id, shares}] for sells, optional reason",
           "items": {"type": "object", "properties": {
               "account_id": {"type": "string"}, "ticker": {"type": "string"},
               "action": {"type": "string", "enum": ["buy", "sell"]}, "shares": {"type": "integer"},
               "lots": {"type": "array", "items": {"type": "object", "properties": {
                   "lot_id": {"type": "string"}, "shares": {"type": "integer"}}}},
               "reason": {"type": "string"}}, "required": ["account_id", "ticker", "action", "shares"]}}


def _one(name, description, props=None, required=None):
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": props or {}, "required": required or []}}


TOOL_SPECS = [
    _one("list_households", "Every client household with value, worst drift, band breaches, harvestable losses, "
                            "flags and the latest proposal status. needs_action=true lists only those that need work.",
         {"needs_action": {"type": "boolean"}}),
    _one("get_household", "A household's investment policy: model and targets, tolerance bands, tax rates and gains "
                          "realized this year, annual gains budget, concentrated or restricted securities, account "
                          "authority (discretionary or not), accounts with cash, and scheduled cash flows.",
         {"household_id": _HH}, ["household_id"]),
    _one("get_holdings", "Tax lots: shares, cost, unrealized gain, short or long term and the date a short-term lot "
                         "turns long-term. Optional account_id or ticker filter.",
         {"household_id": _HH, "account_id": {"type": "string"}, "ticker": {"type": "string"}}, ["household_id"]),
    _one("get_drift", "Each asset class's weight against the target and its tolerance band, and which classes are "
                      "outside the band.", {"household_id": _HH}, ["household_id"]),
    _one("get_transactions", "Transactions in the last N days (default 60): purchases, dividend reinvestments, sales "
                             "with realized gains, deposits, withdrawals, and scheduled ones.",
         {"household_id": _HH, "days": {"type": "integer"}}, ["household_id"]),
    _one("list_securities", "The approved fund list with asset class, index tracked, expense ratio, price, and the "
                            "replacement fund on a different index.", {"asset_class": {"type": "string"}}),
    _one("check_wash_sale", "Wash-sale exposure for one fund across all the household's accounts: substantially "
                            "identical funds, purchases and losses in the last 30 days, scheduled purchases, and "
                            "whether it is safe to sell at a loss or buy today.",
         {"household_id": _HH, "ticker": {"type": "string"}}, ["household_id", "ticker"]),
    _one("propose_rebalance", "Run the tax-aware rebalancing engine. Returns trades with lots, realized gains, "
                              "estimated tax, wash-sale findings, drift before and after, notes on anything held back, "
                              "approvals needed, and engine.proposed_trades to pass to save_proposal. Options: harvest "
                              "(tax-loss harvest swaps, default true), defer_short_term (hold short-term lots that turn "
                              "long-term within 30 days, default true), gains_budget (override the IPS budget, dollars "
                              "for the year), force (rebalance even inside the bands).",
         {"household_id": _HH, "harvest": {"type": "boolean"}, "defer_short_term": {"type": "boolean"},
          "gains_budget": {"type": "number"}, "force": {"type": "boolean"}}, ["household_id"]),
    _one("evaluate_trades", "Check a custom list of trades with the same engine (lots, gains, tax, wash sales, drift, "
                            "approvals) without saving anything.",
         {"household_id": _HH, "trades": _TRADES}, ["household_id", "trades"]),
    _one("save_proposal", "Save trades as a draft proposal for the advisor. The engine re-checks them. Returns the "
                          "proposal id.",
         {"household_id": _HH, "trades": _TRADES,
          "rationale": {"type": "string", "description": "3-6 sentences for the advisor: why, how, tax impact"},
          "client_summary": {"type": "string", "description": "3-5 plain-English sentences the advisor could send "
                                                              "to the client"},
          "open_items": {"type": "array", "items": {"type": "string"}}},
         ["household_id", "trades", "rationale"]),
    _one("submit_for_approval", "Send a draft proposal to the advisor's approval queue.",
         {"proposal_id": _PRP, "note": {"type": "string"}}, ["proposal_id"]),
    _one("get_proposal", "A proposal with its markdown, trades, status and audit history.",
         {"proposal_id": _PRP}, ["proposal_id"]),
    _one("list_proposals", "Proposals, optionally filtered by status (draft, pending_approval, pending_principal, "
                           "approved, rejected, changes_requested, superseded) or household.",
         {"status": {"type": "string"}, "household_id": {"type": "string"}}),
]
TOOL_NAMES = {t["name"] for t in TOOL_SPECS}
assert TOOL_NAMES <= set(REGISTRY), TOOL_NAMES - set(REGISTRY)


class RebalTools:
    """Runs tool functions on one case-database connection and returns JSON strings for the model."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def call(self, name: str, args: dict) -> str:
        if name not in TOOL_NAMES:
            return json.dumps({"error": f"Unknown tool {name}"})
        fn, needs_conn = REGISTRY[name]
        kwargs = dict(args or {})
        if needs_conn:
            kwargs["conn"] = self.conn
        try:
            return json.dumps(fn(**kwargs), default=str)
        except (LookupError, ValueError, TypeError, PermissionError) as exc:
            return json.dumps({"error": str(exc)})
        except Exception as exc:  # report, don't crash: the model can explain the failure
            return json.dumps({"error": f"{type(exc).__name__}: {exc}"})


def _request(model: str, messages: list) -> dict:
    system = [{"type": "text", "text": SYSTEM_PROMPT.format(today=date.today().isoformat(), price_date=config.PRICE_DATE.isoformat(),
                                                    as_of=config.AS_OF.isoformat()),
               "cache_control": {"type": "ephemeral"}}]
    tools = [dict(t) for t in TOOL_SPECS]
    tools[-1] = {**tools[-1], "cache_control": {"type": "ephemeral"}}
    return dict(model=model, max_tokens=32000, system=system, tools=tools, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": EFFORT},
                # If a safety classifier declines, the API retries on a fallback model instead of failing.
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")


def stream_turn(client, tools: RebalTools, messages: list, model: str = DEFAULT_MODEL, max_steps: int = 16):
    """Answer the last user message, yielding events as they happen:

    {"type": "text", "text": ...}                 a piece of the answer, as Claude writes it
    {"type": "tool", "name", "input", "result"}   a tool call and its parsed JSON result
    {"type": "stopped", "text": ...}              gave up (too many steps, output cut off, or declined)

    `messages` is updated in place, so the conversation continues on the next call."""
    for _ in range(max_steps):
        with client.beta.messages.stream(**_request(model, messages)) as stream:
            for text in stream.text_stream:
                yield {"type": "text", "text": text}
            final = stream.get_final_message()
        messages.append({"role": "assistant", "content": final.content})
        if final.stop_reason == "refusal":
            yield {"type": "stopped", "text": "The model declined this request. Try rephrasing the question."}
            return
        if final.stop_reason == "max_tokens":
            yield {"type": "stopped", "text": "The answer was cut off; ask a narrower question."}
            return
        if final.stop_reason != "tool_use":
            return
        results = []
        for block in final.content:
            if block.type != "tool_use":
                continue
            out = tools.call(block.name, block.input)
            try:
                parsed = json.loads(out)
            except ValueError:
                parsed = {"raw": out}
            yield {"type": "tool", "name": block.name, "input": block.input, "result": parsed}
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": out,
                            **({"is_error": True} if isinstance(parsed, dict) and "error" in parsed else {})})
        messages.append({"role": "user", "content": results})
    yield {"type": "stopped", "text": "Stopped after too many tool steps; try a narrower question."}


def answer(client, tools: RebalTools, messages: list, model: str = DEFAULT_MODEL, verbose: bool = False) -> str:
    parts = []
    for ev in stream_turn(client, tools, messages, model):
        if ev["type"] == "text":
            parts.append(ev["text"])
        elif ev["type"] == "tool" and verbose:
            print(f"  → {ev['name']}({json.dumps(ev['input'])})", file=sys.stderr)
        elif ev["type"] == "stopped":
            parts.append(ev["text"])
    return "".join(parts)


def find_api_key() -> str | None:
    """ANTHROPIC_API_KEY from the environment, else from a .env file in the current or project folder.
    None means: let the SDK find credentials itself (for example a profile from `ant auth login`)."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip().strip('"').strip("'")
    if key:
        return key
    for folder in (os.getcwd(), str(config.PROJECT_ROOT)):
        env_file = os.path.join(folder, ".env")
        if os.path.exists(env_file):
            with open(env_file, encoding="utf-8-sig") as fh:
                for line in fh:
                    name, _, value = line.partition("=")
                    if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
                        return value.strip().strip('"').strip("'")
    return None


def make_client():
    import anthropic
    key = find_api_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Portfolio rebalancing copilot (Claude)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("-q", "--question")
    ap.add_argument("-v", "--verbose", action="store_true", help="Print tool calls")
    args = ap.parse_args(argv)
    try:
        client = make_client()
    except ImportError:
        sys.exit("Install the Anthropic SDK first: pip install anthropic")
    tools = RebalTools(connect())
    messages: list = []
    if args.question:
        messages.append({"role": "user", "content": args.question})
        print(answer(client, tools, messages, args.model, args.verbose))
        return 0
    print("Rebalancing copilot. Synthetic clients. Ctrl-C to quit.\n")
    while True:
        try:
            q = input("you › ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if q:
            messages.append({"role": "user", "content": q})
            print("\ncopilot › " + answer(client, tools, messages, args.model, args.verbose) + "\n")


if __name__ == "__main__":
    sys.exit(main())
