"""MCP server: the rebalancing copilot's tools, for Claude Desktop or Claude Code.

Run:  python -m rebal.server        (stdio transport)

Like the chat agent, it can save and submit proposals but cannot approve one or place an order. Decisions are
recorded by a named person in the web app (Approvals page) or with `python -m rebal.cli decide`."""
from __future__ import annotations

import json
from typing import Optional

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import tools as t

INSTRUCTIONS = """Tax-aware portfolio rebalancing for wealth advisors (synthetic clients, prices as of 15 Dec 2026).
Tools for households, drift, tax lots, transactions, the fund list and wash-sale checks; a deterministic engine that
proposes trades with tax estimates; and proposals for advisor approval. Every number comes from the engine. You can
save and submit a proposal; you cannot approve one or place an order."""

mcp = _Server("rebalancing-copilot", instructions=INSTRUCTIONS)


def _j(x) -> str:
    return json.dumps(x, default=str, indent=1, ensure_ascii=False)


@mcp.tool()
def list_households(needs_action: bool = False) -> str:
    """Every household with value, worst drift, breaches, harvestable losses, flags and latest proposal status."""
    return _j(t.list_households(needs_action))


@mcp.tool()
def get_household(household_id: str) -> str:
    """Investment policy, tax rates, gains budget, restrictions, accounts and scheduled cash flows."""
    return _j(t.get_household(household_id))


@mcp.tool()
def get_holdings(household_id: str, account_id: Optional[str] = None, ticker: Optional[str] = None) -> str:
    """Tax lots with cost, unrealized gain, term and the date short-term lots turn long-term."""
    return _j(t.get_holdings(household_id, account_id, ticker))


@mcp.tool()
def get_drift(household_id: str) -> str:
    """Asset-class weights against target and tolerance bands."""
    return _j(t.get_drift(household_id))


@mcp.tool()
def get_transactions(household_id: str, days: int = 60) -> str:
    """Recent and scheduled transactions."""
    return _j(t.get_transactions(household_id, days))


@mcp.tool()
def list_securities(asset_class: Optional[str] = None) -> str:
    """Approved funds with index tracked and replacement fund."""
    return _j(t.list_securities(asset_class))


@mcp.tool()
def check_wash_sale(household_id: str, ticker: str) -> str:
    """Wash-sale exposure for one fund across all household accounts."""
    return _j(t.check_wash_sale(household_id, ticker))


@mcp.tool()
def propose_rebalance(household_id: str, harvest: bool = True, defer_short_term: bool = True,
                      gains_budget: Optional[float] = None, force: bool = False) -> str:
    """Run the tax-aware rebalancing engine. Nothing is saved."""
    return _j(t.propose_rebalance(household_id, harvest, defer_short_term, gains_budget, force))


@mcp.tool()
def evaluate_trades(household_id: str, trades: list[dict]) -> str:
    """Check custom trades (account_id, ticker, action, shares, optional lots) with the engine."""
    return _j(t.evaluate_trades(household_id, trades))


@mcp.tool()
def save_proposal(household_id: str, trades: list[dict], rationale: str, client_summary: str = "",
                  open_items: Optional[list[str]] = None) -> str:
    """Save trades as a draft proposal for advisor approval."""
    return _j(t.save_proposal(household_id, trades, rationale, client_summary, open_items))


@mcp.tool()
def submit_for_approval(proposal_id: str, note: str = "") -> str:
    """Send a draft proposal to the approval queue."""
    return _j(t.submit_for_approval(proposal_id, note))


@mcp.tool()
def get_proposal(proposal_id: str) -> str:
    """A proposal with markdown, trades, status and history."""
    return _j(t.get_proposal(proposal_id))


@mcp.tool()
def list_proposals(status: Optional[str] = None, household_id: Optional[str] = None) -> str:
    """Proposals, optionally filtered by status or household."""
    return _j(t.list_proposals(status, household_id))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
