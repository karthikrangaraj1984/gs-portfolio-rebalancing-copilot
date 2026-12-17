"""The tool surface shared by the Claude agent, the MCP server and the web app. Each function returns plain
JSON-ready data. There is deliberately no tool that approves a proposal or places an order: that is a human step."""
from __future__ import annotations

from datetime import timedelta

from . import config, proposals
from .data import household, household_accounts, households, scheduled, securities, transactions
from .engine import evaluate, index_of, propose, rates
from .portfolio import Book, reserved_cash


def _summary(hid: str) -> dict:
    b = Book(hid)
    hh = b.hh
    drift = b.drift()
    worst = max(drift, key=lambda d: abs(d["drift_pp"]))
    harvestable = 0.0
    for aid, a in b.accounts.items():
        if b.is_taxable(aid):
            for l in a["lots"]:
                v = b.lot_view(l)
                if v["unrealized_gain"] <= -config.HARVEST_MIN_LOSS_USD and -v["unrealized_pct"] >= config.HARVEST_MIN_LOSS_PCT:
                    harvestable -= v["unrealized_gain"]
    conc = hh["concentrated_ticker"]
    flags = []
    if any(d["breach"] for d in drift):
        flags.append("outside band")
    if reserved_cash(hid):
        flags.append("withdrawal due")
    if drift[-1]["drift_pp"] > drift[-1]["band_pp"]:
        flags.append("excess cash")
    if harvestable:
        flags.append("harvestable losses")
    if conc:
        flags.append("concentrated stock")
    if hh["restricted"]:
        flags.append("restricted security")
    if not hh["discretionary"]:
        flags.append("non-discretionary")
    return {"household_id": hid, "name": hh["name"], "advisor": hh["advisor"], "model": hh["model"],
            "value": round(b.total(), 2), "accounts": len(b.accounts),
            "max_drift_pp": worst["drift_pp"], "max_drift_class": worst["label"],
            "breaches": [d["label"] for d in drift if d["breach"]],
            "harvestable_losses": round(harvestable, 2), "flags": flags}


def list_households(needs_action: bool = False, conn=None) -> dict:
    """Every household with value, worst drift, band breaches, harvestable losses and the latest proposal."""
    latest = {}
    for p in reversed(proposals.list_proposals(conn=conn)):
        latest[p["household_id"]] = p
    rows = []
    for hid in households():
        s = _summary(hid)
        p = latest.get(hid)
        s["proposal_id"] = p["proposal_id"] if p else None
        s["proposal_status"] = p["status"] if p else "none"
        if needs_action and not (s["breaches"] or "withdrawal due" in s["flags"] or s["harvestable_losses"]):
            continue
        rows.append(s)
    return {"as_of": config.AS_OF.isoformat(), "prices_as_of": config.PRICE_DATE.isoformat(), "count": len(rows),
            "households": rows, "note": "All clients and securities are synthetic."}


def get_household(household_id: str) -> dict:
    """The investment policy (model, bands, tax rates, gains budget, restrictions), accounts and cash flows."""
    hh = household(household_id)
    b = Book(hh["household_id"])
    accts = []
    for aid, a in b.accounts.items():
        mv = sum(l["shares"] * b.price(l["ticker"]) for l in a["lots"])
        accts.append({"account_id": aid, "name": a["name"], "type": a["type"], "owner": a["owner"],
                      "cash": round(a["cash"], 2), "invested": round(mv, 2), "total": round(mv + a["cash"], 2),
                      "reserved_for_withdrawal": b.reserved.get(aid, 0.0)})
    return {"household_id": hh["household_id"], "name": hh["name"], "members": hh["members"],
            "advisor": hh["advisor"], "discretionary": hh["discretionary"], "model": hh["model"],
            "targets_pct": b.targets, "bands_pp": {d["asset_class"]: d["band_pp"] for d in b.drift()},
            "band_rule": "5/25: the smaller of 5 points or 25% of the target, at least 1 point",
            "tax": {"federal_ordinary_pct": hh["fed_ordinary"], "federal_ltcg_pct": hh["fed_ltcg"],
                    "niit": hh["niit"], "state_pct": hh["state_rate"], **rates(hh),
                    "realized_ytd_short_term": hh["realized_ytd_st"], "realized_ytd_long_term": hh["realized_ytd_lt"],
                    "loss_carryforward": hh["loss_carryforward"]},
            "gains_budget": hh["gains_budget"], "concentrated_ticker": hh["concentrated_ticker"] or None,
            "restricted": hh["restricted"], "restriction_note": hh["restriction_note"] or None,
            "notes": hh["notes"], "value": round(b.total(), 2), "accounts": accts,
            "scheduled_cash_flows": [
                {**{k: v for k, v in s.items() if k != "date"}, "date": s["date"].isoformat()}
                for s in scheduled() if s["account_id"] in b.accounts]}


def get_holdings(household_id: str, account_id: str | None = None, ticker: str | None = None) -> dict:
    """Tax lots with cost, unrealized gain, short/long term and the date each short-term lot turns long-term."""
    b = Book(household_id)
    rows = []
    for aid, a in b.accounts.items():
        if account_id and aid != account_id.strip().upper():
            continue
        for l in a["lots"]:
            if ticker and l["ticker"] != ticker.strip().upper():
                continue
            rows.append({**b.lot_view(l), "account_type": a["type"],
                         "restricted": l["ticker"] in b.hh["restricted"]})
    rows.sort(key=lambda r: (r["account_id"], r["asset_class"], r["ticker"], r["acquired"]))
    return {"household_id": b.hid, "lots": rows, "count": len(rows),
            "cash": {aid: round(a["cash"], 2) for aid, a in b.accounts.items()}}


def get_drift(household_id: str) -> dict:
    """Current weight of each asset class against the target model and its tolerance band."""
    b = Book(household_id)
    return {"household_id": b.hid, "model": b.hh["model"], "investable_value": round(b.investable(), 2),
            "reserved_cash": b.reserved, "drift": b.drift(),
            "breaches": [d["asset_class"] for d in b.drift() if d["breach"]]}


def get_transactions(household_id: str, days: int = 60) -> dict:
    """Recent transactions (purchases, sales with realized gains, deposits, withdrawals) and scheduled ones."""
    accts = {a["account_id"] for a in household_accounts(household_id)}
    since = config.AS_OF - timedelta(days=int(days or 60))
    rows = [{**{k: v for k, v in t.items() if k != "date"}, "date": t["date"].isoformat()}
            for t in transactions() if t["account_id"] in accts and t["date"] >= since]
    sched = [{**{k: v for k, v in s.items() if k != "date"}, "date": s["date"].isoformat()}
             for s in scheduled() if s["account_id"] in accts]
    return {"household_id": household(household_id)["household_id"], "since": since.isoformat(),
            "transactions": rows, "scheduled": sched}


def list_securities(asset_class: str | None = None) -> dict:
    """The approved fund list: asset class, index tracked, expense ratio, price and the replacement fund on a
    different index (for tax-loss harvesting without a wash sale)."""
    rows = [s for s in securities().values() if not asset_class or s["asset_class"] == asset_class.strip().lower()]
    return {"securities": rows, "prices_as_of": config.PRICE_DATE.isoformat(),
            "wash_sale_policy": "Funds tracking the same index are treated as substantially identical. A fund on a "
                                "different index in the same asset class is an acceptable replacement."}


def check_wash_sale(household_id: str, ticker: str) -> dict:
    """Wash-sale exposure for one fund across every account in the household: substantially identical funds,
    purchases in the last 30 days, losses realized in the last 30 days, scheduled automatic purchases, and whether
    it is safe to sell it at a loss or to buy it today."""
    b = Book(household_id)
    t = ticker.strip().upper()
    if t not in b.secs:
        raise LookupError(f"No security {ticker}")
    idx = index_of(b, t)
    same = [s for s, v in b.secs.items() if index_of(b, s) == idx]
    start, end = config.AS_OF - timedelta(days=config.WASH_WINDOW_DAYS), config.AS_OF + timedelta(days=config.WASH_WINDOW_DAYS)
    buys = [{"account_id": l["account_id"], "account_type": b.accounts[l["account_id"]]["type"], "ticker": l["ticker"],
             "shares": l["shares"], "acquired": l["acquired"].isoformat(), "lot_id": l["lot_id"]}
            for a in b.accounts.values() for l in a["lots"] if l["ticker"] in same and l["acquired"] >= start]
    losses = [{**{k: v for k, v in x.items() if k != "date"}, "date": x["date"].isoformat()} for x in transactions()
              if x["account_id"] in b.accounts and x["ticker"] in same and x["action"] == "sell"
              and (x["realized_gain"] or 0) < 0 and x["date"] >= start]
    sched = [{**{k: v for k, v in s.items() if k != "date"}, "date": s["date"].isoformat()} for s in scheduled()
             if s["account_id"] in b.accounts and s["ticker"] in same and config.AS_OF < s["date"] <= end]
    repl = b.secs[t]["replacement"]
    return {"household_id": b.hid, "ticker": t, "index": idx, "substantially_identical": same,
            "window": [start.isoformat(), end.isoformat()], "purchases_in_last_30_days": buys,
            "losses_realized_in_last_30_days": losses, "scheduled_purchases_next_30_days": sched,
            "safe_to_sell_at_a_loss": not buys and not sched,
            "safe_to_buy_today": not losses,
            "replacement": repl or None,
            "replacement_index": index_of(b, repl) if repl else None,
            "notes": ("Selling at a loss would be partly washed by the purchases listed (in any account, IRAs "
                      "included, where the loss is lost for good). Sell recent lots in the same account in the same "
                      "trade, and pause scheduled purchases or move them to the replacement fund.") if (buys or sched)
                     else "No purchases of substantially identical funds in the window."}


def propose_rebalance(household_id: str, harvest: bool = True, defer_short_term: bool = True,
                      gains_budget: float | None = None, force: bool = False) -> dict:
    """Run the tax-aware rebalancing engine. Returns trades with lots, tax estimate, wash-sale checks, drift before
    and after, notes on what it held back, and approvals needed. Nothing is saved."""
    return propose(household_id, harvest=harvest, defer_short_term=defer_short_term, gains_budget=gains_budget,
                   force=force)


def evaluate_trades(household_id: str, trades: list[dict]) -> dict:
    """Check a custom list of trades with the same engine: lots, gains, tax, wash sales, drift and approvals."""
    return evaluate(household_id, trades)


def save_proposal(household_id: str, trades: list[dict], rationale: str, client_summary: str = "",
                  open_items: list[str] | None = None, conn=None) -> dict:
    return proposals.save_proposal(household_id, trades, rationale, client_summary, open_items, conn=conn)


def submit_for_approval(proposal_id: str, note: str = "", conn=None) -> dict:
    return proposals.submit_for_approval(proposal_id, note=note, conn=conn)


def get_proposal(proposal_id: str, conn=None) -> dict:
    p = proposals.get_proposal(proposal_id, conn=conn, full=False)
    return p


def list_proposals(status: str | None = None, household_id: str | None = None, conn=None) -> dict:
    return {"proposals": proposals.list_proposals(status, household_id, conn=conn)}


# name -> (function, needs a database connection)
REGISTRY = {
    "list_households": (list_households, True),
    "get_household": (get_household, False),
    "get_holdings": (get_holdings, False),
    "get_drift": (get_drift, False),
    "get_transactions": (get_transactions, False),
    "list_securities": (list_securities, False),
    "check_wash_sale": (check_wash_sale, False),
    "propose_rebalance": (propose_rebalance, False),
    "evaluate_trades": (evaluate_trades, False),
    "save_proposal": (save_proposal, True),
    "submit_for_approval": (submit_for_approval, True),
    "get_proposal": (get_proposal, True),
    "list_proposals": (list_proposals, True),
}
