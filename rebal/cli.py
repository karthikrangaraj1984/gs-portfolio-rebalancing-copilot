"""Command line for the rebalancing copilot.

    python -m rebal.cli households                   # the book: drift, breaches, flags
    python -m rebal.cli drift H-101                  # asset-class drift for one household
    python -m rebal.cli lots H-102 --account H102-TAX
    python -m rebal.cli propose H-102                # run the engine (no Claude), print trades and tax
    python -m rebal.cli propose H-108 --no-defer     # the same, selling short-term lots now
    python -m rebal.cli save H-101 --submit          # save the engine's plan as a proposal
    python -m rebal.cli proposals --status pending_approval
    python -m rebal.cli show PRP-H101-1
    python -m rebal.cli decide PRP-H101-1 approve --reviewer "Dana Whitfield" --rationale "Fixes drift at no tax"
    python -m rebal.cli audit
    python -m rebal.cli reset                        # delete all proposals and the audit trail
"""
from __future__ import annotations

import argparse
import sys

from . import config, proposals
from .engine import propose
from .tools import get_drift, get_holdings, list_households


def _table(rows: list[dict], cols: list[str]):
    if not rows:
        print("(none)")
        return
    s = lambda v: "" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v))
    w = {c: max(len(c), *(len(s(r.get(c))) for r in rows)) for c in cols}
    print("  ".join(c.ljust(w[c]) for c in cols))
    print("  ".join("-" * w[c] for c in cols))
    for r in rows:
        print("  ".join(s(r.get(c)).ljust(w[c]) for c in cols))


def _print_plan(p: dict):
    print(f"{p['household_id']} {p['household']} ({p['model']}) · ${p['household_value']:,.0f} · "
          f"max drift {p['max_drift_before_pp']:+.1f} pp -> {p['max_drift_after_pp']:+.1f} pp")
    _table(p["trades"], ["account_id", "action", "ticker", "shares", "amount", "realized_gain", "reason"])
    t = p["tax"]
    print(f"\nShort-term gains ${t['short_term_gains']:,.0f} · long-term ${t['long_term_gains']:,.0f} · losses "
          f"harvested ${t['losses_harvested']:,.0f} · wash-sale disallowed ${t['wash_sale_disallowed']:,.0f} · "
          f"estimated tax ${t['estimated_tax']:,.0f}")
    for n in p.get("engine", {}).get("notes", []):
        print(f"  note: {n}")
    for w in p["warnings"]:
        print(f"  warning: {w}")
    a = p["approvals"]
    print(f"Approvals: advisor{' + supervising principal' if a['supervising_principal'] else ''}"
          f"{' + client consent' if a['client_consent'] else ''}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Portfolio rebalancing copilot (synthetic data)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the proposals database")
    sub.add_parser("households")
    p = sub.add_parser("drift"); p.add_argument("household_id")
    p = sub.add_parser("lots"); p.add_argument("household_id"); p.add_argument("--account")
    for name in ("propose", "save"):
        p = sub.add_parser(name); p.add_argument("household_id")
        p.add_argument("--no-harvest", action="store_true"); p.add_argument("--no-defer", action="store_true")
        p.add_argument("--force", action="store_true")
        if name == "save":
            p.add_argument("--submit", action="store_true")
    p = sub.add_parser("proposals"); p.add_argument("--status"); p.add_argument("--household")
    p = sub.add_parser("show"); p.add_argument("proposal_id")
    p = sub.add_parser("decide"); p.add_argument("proposal_id"); p.add_argument("decision", choices=sorted(proposals.DECISIONS))
    p.add_argument("--reviewer", required=True); p.add_argument("--rationale", required=True)
    p.add_argument("--client-consent", default="")
    p = sub.add_parser("audit"); p.add_argument("--proposal")
    sub.add_parser("reset")
    a = ap.parse_args(argv)
    conn = proposals.connect()
    try:
        if a.cmd == "init":
            print(f"Proposals database ready at {config.DB_PATH}. Prices as of {config.PRICE_DATE}, review date {config.AS_OF}.")
        elif a.cmd == "households":
            rows = list_households(conn=conn)["households"]
            for r in rows:
                r["breaches"] = ", ".join(r["breaches"]); r["flags"] = ", ".join(r["flags"])
            _table(rows, ["household_id", "name", "model", "value", "max_drift_pp", "breaches", "flags", "proposal_status"])
        elif a.cmd == "drift":
            _table(get_drift(a.household_id)["drift"], ["label", "target_pct", "weight_pct", "drift_pp", "band_pp", "breach"])
        elif a.cmd == "lots":
            _table(get_holdings(a.household_id, a.account)["lots"],
                   ["lot_id", "ticker", "shares", "cost_per_share", "acquired", "market_value", "unrealized_gain", "term", "long_term_on"])
        elif a.cmd in ("propose", "save"):
            plan = propose(a.household_id, harvest=not a.no_harvest, defer_short_term=not a.no_defer, force=a.force)
            _print_plan(plan)
            if a.cmd == "save":
                out = proposals.save_proposal(a.household_id, plan["engine"]["proposed_trades"],
                                              "Engine plan saved from the command line without a Claude review.",
                                              created_by="cli", conn=conn)
                print(f"\nSaved {out['proposal_id']}.")
                if a.submit:
                    proposals.submit_for_approval(out["proposal_id"], actor="cli", conn=conn)
                    print("Submitted for approval.")
        elif a.cmd == "proposals":
            _table(proposals.list_proposals(a.status, a.household, conn=conn),
                   ["proposal_id", "household_id", "status", "estimated_tax", "needs_principal", "needs_consent", "created_by", "created_at"])
        elif a.cmd == "show":
            print(proposals.get_proposal(a.proposal_id, conn=conn)["markdown"])
        elif a.cmd == "decide":
            out = proposals.record_decision(a.proposal_id, a.decision, a.reviewer, a.rationale, a.client_consent, conn=conn)
            print(f"{out['proposal_id']} is now {out['status']} (by {out['decided_by']}). {out.get('message', '')}".strip())
        elif a.cmd == "audit":
            _table(proposals.audit_trail(a.proposal, conn=conn),
                   ["ts", "proposal_id", "actor", "actor_type", "action", "from_status", "to_status", "note"])
        elif a.cmd == "reset":
            proposals.reset(conn)
            print("All proposals and audit events deleted.")
    except (LookupError, ValueError, PermissionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
