"""Rebalancing proposals and the advisor approval workflow, stored in SQLite with a full audit trail.

    draft ──submit──▶ pending_approval ──approve──▶ approved (orders staged for the trading desk, simulated)
                            │           ──approve, when a principal must also sign──▶ pending_principal
                            │                                     ──approve (a supervising principal)──▶ approved
                            │           ──request_changes──▶ changes_requested
                            └───────────── reject ─────────▶ rejected

Claude can save and submit a proposal. Only a named person can record a decision: the agent has no tool for it and
`record_decision` refuses the agent's identity. A supervising principal must also approve when the estimated tax
is over $25,000 or the plan sells a concentrated stock, and a non-discretionary account needs the client's consent
recorded with the approval. Nothing is ever sent to a market: an approved proposal only produces an order list."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import config
from .data import household
from .engine import evaluate

AGENT_ACTOR = "rebalancing-copilot"
DECISIONS = {"approve", "reject", "request_changes"}
OPEN = ("draft", "pending_approval", "pending_principal")
STATUS_LABEL = {"draft": "Draft", "pending_approval": "Awaiting advisor", "pending_principal": "Awaiting principal",
                "approved": "Approved (orders staged)", "rejected": "Rejected",
                "changes_requested": "Changes requested", "superseded": "Superseded"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
  proposal_id TEXT PRIMARY KEY, household_id TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL,
  created_by TEXT NOT NULL, status TEXT NOT NULL, rationale TEXT, client_summary TEXT, open_items TEXT,
  trades TEXT, evaluation TEXT, markdown TEXT, needs_principal INTEGER, needs_consent INTEGER,
  estimated_tax REAL, first_approver TEXT, client_consent TEXT, orders TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT NOT NULL, ts TEXT NOT NULL, actor TEXT NOT NULL,
  actor_type TEXT NOT NULL, action TEXT NOT NULL, from_status TEXT, to_status TEXT, note TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _log(conn, pid, actor, action, frm, to, note=""):
    conn.execute("INSERT INTO events (proposal_id, ts, actor, actor_type, action, from_status, to_status, note) "
                 "VALUES (?,?,?,?,?,?,?,?)", (pid, _now(), actor, "agent" if actor == AGENT_ACTOR else "human",
                                              action, frm, to, note))


def _row(conn, pid: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", ((pid or "").strip().upper(),)).fetchone()
    if row is None:
        raise LookupError(f"No proposal {pid}")
    return row


def _money(x) -> str:
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def render(ev: dict, pid: str, created_by: str, rationale: str, client_summary: str, open_items: list[str]) -> str:
    hh = household(ev["household_id"])
    t = ev["tax"]
    out = [f"# Rebalancing proposal {pid}", "",
           f"**Household:** {ev['household_id']} {hh['name']} ({hh['members']})  ",
           f"**Model:** {hh['model']} · **Advisor:** {hh['advisor']} · "
           f"**Account authority:** {'discretionary' if hh['discretionary'] else 'non-discretionary (client consent needed)'}  ",
           f"**Prices as of:** {config.PRICE_DATE:%d %b %Y} close · **Prepared:** {config.AS_OF:%d %b %Y} by {created_by}  ",
           f"**Household value:** ${ev['household_value']:,.0f} · **Trades:** {ev['trade_count']} · "
           f"**Turnover:** ${ev['turnover_usd']:,.0f}", "",
           "> Synthetic clients and securities for a demonstration. Not investment or tax advice.", "",
           "## Why", "", rationale.strip() or "_No rationale given._", "",
           "## For the client", "", client_summary.strip() or "_No client summary given._", "",
           "## Trades", ""]
    if ev["trades"]:
        out += ["| Account | Action | Security | Shares | Amount | Realized gain | Reason |", "|---|---|---|---:|---:|---:|---|"]
        for r in ev["trades"]:
            g = r.get("realized_gain")
            out.append(f"| {r['account_id']} ({r['account_type']}) | {r['action']} | {r['ticker']} | {r['shares']:,} | "
                       f"${r['amount']:,.0f} | {'' if g is None else _money(g)} | {r['reason']} |")
    else:
        out.append("No trades.")
    out += ["", "## Drift", "", "| Asset class | Target | Before | After | Band |", "|---|---:|---:|---:|---:|"]
    for b, a in zip(ev["drift_before"], ev["drift_after"]):
        out.append(f"| {b['label']} | {b['target_pct']:.0f}% | {b['weight_pct']:.1f}% ({b['drift_pp']:+.1f}) | "
                   f"{a['weight_pct']:.1f}% ({a['drift_pp']:+.1f}) | ±{b['band_pp']:.1f} |")
    out += ["", "## Tax impact (estimate)", "",
            f"- Short-term gains: {_money(t['short_term_gains'])} · long-term gains: {_money(t['long_term_gains'])}",
            f"- Losses harvested: {_money(t['losses_harvested'])} · disallowed by wash-sale rules: {_money(t['wash_sale_disallowed'])}",
            f"- Estimated change in this year's tax: **{_money(t['estimated_tax'])}** "
            f"(short-term rate {t['rates']['short_term_pct']}%, long-term {t['rates']['long_term_pct']}%)"]
    if ev.get("gains_budget"):
        g = ev["gains_budget"]
        out.append(f"- Gains budget: {_money(g['annual_budget'])} a year; realized so far {_money(g['realized_ytd'])}; "
                   f"this plan {_money(g['this_plan'])}; left after {_money(g['remaining_after'])}")
    out += ["", f"_{t['note']}_", "", "## Checks and warnings", ""]
    out += [f"- {w}" for w in ev["warnings"]] or ["- None."]
    out += ["", "## Open items", ""]
    out += [f"- [ ] {x}" for x in open_items] or ["- None."]
    ap = ev["approvals"]
    need = ["the client's advisor (or another named advisor)"]
    if ap["supervising_principal"]:
        need.append("a supervising principal, because " + " and ".join(ap["principal_reasons"]))
    if ap["client_consent"]:
        need.append("the client's consent, recorded with the approval")
    out += ["", "## Approval", "", "Needs " + "; ".join(need) + ". Claude prepared this proposal and cannot approve "
            "it. Approval stages orders for the trading desk (simulated): nothing is sent to a market from this demo."]
    return "\n".join(out)


def save_proposal(household_id: str, trades: list[dict], rationale: str, client_summary: str = "",
                  open_items: list[str] | None = None, created_by: str = AGENT_ACTOR, conn=None) -> dict:
    """Evaluate the trades with the engine and save them as a draft proposal. An open proposal for the same
    household is superseded."""
    conn = conn or connect()
    ev = evaluate(household_id, trades)
    hid = ev["household_id"]
    items = [x.strip() for x in (open_items or []) if x and x.strip()]
    version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM proposals WHERE household_id = ?",
                           (hid,)).fetchone()[0]
    pid = f"PRP-{hid.replace('-', '')}-{version}"
    md = render(ev, pid, created_by, rationale or "", client_summary or "", items)
    for old in conn.execute(f"SELECT proposal_id, status FROM proposals WHERE household_id = ? AND status IN "
                            f"({','.join('?' * len(OPEN))})", (hid, *OPEN)).fetchall():
        conn.execute("UPDATE proposals SET status = 'superseded' WHERE proposal_id = ?", (old["proposal_id"],))
        _log(conn, old["proposal_id"], created_by, "superseded", old["status"], "superseded", f"Replaced by {pid}")
    clean_trades = [{k: t[k] for k in ("account_id", "ticker", "action", "shares", "lots", "reason") if k in t}
                    for t in trades]
    conn.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, hid, version, _now(), created_by, "draft", rationale, client_summary, json.dumps(items),
                  json.dumps(clean_trades), json.dumps(ev, default=str), md,
                  int(ev["approvals"]["supervising_principal"]), int(ev["approvals"]["client_consent"]),
                  ev["tax"]["estimated_tax"], None, None, None))
    _log(conn, pid, created_by, "drafted", None, "draft",
         f"{ev['trade_count']} trades, estimated tax {_money(ev['tax']['estimated_tax'])}")
    conn.commit()
    return {"proposal_id": pid, "status": "draft", "household_id": hid, "trade_count": ev["trade_count"],
            "estimated_tax": ev["tax"]["estimated_tax"], "approvals": ev["approvals"], "warnings": ev["warnings"],
            "next_step": "Call submit_for_approval to send it to the advisor's approval queue."}


def submit_for_approval(proposal_id: str, actor: str = AGENT_ACTOR, note: str = "", conn=None) -> dict:
    conn = conn or connect()
    row = _row(conn, proposal_id)
    if row["status"] != "draft":
        raise ValueError(f"{row['proposal_id']} is {row['status']}; only a draft can be submitted")
    conn.execute("UPDATE proposals SET status = 'pending_approval' WHERE proposal_id = ?", (row["proposal_id"],))
    _log(conn, row["proposal_id"], actor, "submitted", "draft", "pending_approval", note)
    conn.commit()
    return {"proposal_id": row["proposal_id"], "status": "pending_approval",
            "message": "Submitted. A named advisor must now approve, reject or ask for changes."}


def _orders(ev: dict) -> list[dict]:
    """The order list an approval stages for the trading desk. Simulated: nothing is sent anywhere."""
    out = []
    for i, t in enumerate(sorted(ev["trades"], key=lambda t: (t["account_id"], t["action"] != "sell")), start=1):
        out.append({"order": i, "account_id": t["account_id"], "side": t["action"].upper(), "ticker": t["ticker"],
                    "shares": t["shares"], "type": "MARKET (simulated)", "est_amount": t["amount"],
                    "lots": ", ".join(l["lot_id"] for l in t.get("lots", [])) or "",
                    "note": "sell before buys in the same account" if t["action"] == "sell" else ""})
    return out


def record_decision(proposal_id: str, decision: str, reviewer: str, rationale: str, client_consent: str = "",
                    conn=None) -> dict:
    """A person's decision. Enforces a named reviewer who is not the agent, a written rationale, the client's
    consent for non-discretionary accounts, and a second approval by a different, supervising principal when
    the plan needs one."""
    conn = conn or connect()
    row = _row(conn, proposal_id)
    decision = (decision or "").strip().lower()
    reviewer, rationale, consent = (reviewer or "").strip(), (rationale or "").strip(), (client_consent or "").strip()
    if decision not in DECISIONS:
        raise ValueError(f"Decision must be one of {sorted(DECISIONS)}")
    if not reviewer or reviewer.lower() == AGENT_ACTOR or "claude" in reviewer.lower():
        raise PermissionError("A decision must be recorded by a named person, not the copilot")
    if len(rationale) < 10:
        raise ValueError("Give a rationale of at least 10 characters")
    status = row["status"]
    if status not in ("pending_approval", "pending_principal"):
        raise ValueError(f"{row['proposal_id']} is {status}; decisions can only be made on proposals awaiting approval")
    pid = row["proposal_id"]
    final = {"reject": "rejected", "request_changes": "changes_requested"}
    out = {"proposal_id": pid, "decided_by": reviewer}
    if decision in final:
        new = final[decision]
        conn.execute("UPDATE proposals SET status = ? WHERE proposal_id = ?", (new, pid))
        _log(conn, pid, reviewer, decision, status, new, rationale)
        conn.commit()
        return {**out, "status": new}
    # approve
    if status == "pending_approval":
        if row["needs_consent"] and len(consent) < 5:
            raise PermissionError("This is a non-discretionary account: record how and when the client agreed")
        if row["needs_principal"]:
            new = "pending_principal"
            out["message"] = ("First approval recorded. A supervising principal (" + ", ".join(sorted(config.PRINCIPALS))
                              + ") must also approve.")
        else:
            new = "approved"
        conn.execute("UPDATE proposals SET status = ?, first_approver = ?, client_consent = ? WHERE proposal_id = ?",
                     (new, reviewer, consent or None, pid))
        note = rationale + (f" | Client consent: {consent}" if consent else "")
    else:
        if reviewer.lower() == (row["first_approver"] or "").lower():
            raise PermissionError("The second approval must come from a different person than the first")
        if reviewer.lower() not in {p.lower() for p in config.PRINCIPALS}:
            raise PermissionError(f"Only a supervising principal ({', '.join(sorted(config.PRINCIPALS))}) can give "
                                  f"the second approval")
        new, note = "approved", rationale
        conn.execute("UPDATE proposals SET status = ? WHERE proposal_id = ?", (new, pid))
    if new == "approved":
        orders = _orders(json.loads(row["evaluation"]))
        conn.execute("UPDATE proposals SET orders = ? WHERE proposal_id = ?", (json.dumps(orders), pid))
        out["orders_staged"] = len(orders)
        out["message"] = (f"Approved. {len(orders)} orders staged for the trading desk (simulated; nothing is sent "
                          f"to a market from this demo).")
    _log(conn, pid, reviewer, "approve", status, new, note)
    conn.commit()
    return {**out, "status": new}


def get_proposal(proposal_id: str, conn=None, full: bool = True) -> dict:
    conn = conn or connect()
    row = _row(conn, proposal_id)
    out = {k: row[k] for k in row.keys()}
    for k in ("open_items", "trades", "evaluation", "orders"):
        out[k] = json.loads(row[k]) if row[k] else ([] if k != "evaluation" else {})
    if not full:
        out.pop("evaluation")
    out["history"] = audit_trail(row["proposal_id"], conn=conn)
    return out


def list_proposals(status: str | None = None, household_id: str | None = None, conn=None) -> list[dict]:
    conn = conn or connect()
    q = ("SELECT proposal_id, household_id, version, created_at, created_by, status, estimated_tax, needs_principal, "
         "needs_consent, first_approver FROM proposals WHERE 1=1")
    args = []
    if status:
        q += " AND status = ?"; args.append(status)
    if household_id:
        q += " AND household_id = ?"; args.append(household_id.strip().upper())
    return [dict(r) for r in conn.execute(q + " ORDER BY created_at DESC, proposal_id DESC", args)]


def audit_trail(proposal_id: str | None = None, conn=None) -> list[dict]:
    conn = conn or connect()
    if proposal_id:
        rows = conn.execute("SELECT * FROM events WHERE proposal_id = ? ORDER BY id", (proposal_id.strip().upper(),))
    else:
        rows = conn.execute("SELECT * FROM events ORDER BY id DESC")
    return [dict(r) for r in rows]


def reset(conn=None):
    conn = conn or connect()
    conn.executescript("DELETE FROM proposals; DELETE FROM events;")
