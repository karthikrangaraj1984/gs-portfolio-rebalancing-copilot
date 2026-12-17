"""Tax-aware rebalancing engine. Deterministic: every number in a proposal comes from here, not from the model.

`propose(household_id)` builds a plan in four steps:

1. **Cash for withdrawals.** A withdrawal scheduled in the next 30 days is set aside, raising cash in that account
   if needed.
2. **Tax-loss harvest swaps** (taxable accounts). A lot with a loss of at least $2,500 and 5% is sold and the
   proceeds go into a fund on a *different* index in the same asset class, so the allocation doesn't change. Recent
   purchases of the same fund in the same account are sold too, so they don't wash the loss.
3. **Rebalance**, if any asset class is outside its band (5/25 rule) or cash is needed: trade first in the IRA and
   Roth accounts, where there is no tax, then in taxable accounts, selling losses first, then long-term gains with
   the highest cost basis, then short-term gains. Short-term lots that turn long-term within 30 days are left
   alone (the saving is reported), the household's annual gains budget is respected, and restricted securities
   are never traded.
4. **Checks** with `evaluate()`: wash sales across all household accounts (including IRAs, where a washed loss is
   lost for good) and scheduled automatic purchases, realized gains and estimated tax, drift after the trades,
   and which approvals the plan needs.

`evaluate(household_id, trades)` runs the same checks on any list of trades, so a person or Claude can test an
alternative. Tax figures are estimates for discussion with the client's tax adviser."""
from __future__ import annotations

import math
from datetime import date, timedelta

from . import config
from .data import transactions, scheduled
from .portfolio import TAX_ADVANTAGED, Book, long_term_date

# ── Tax ──────────────────────────────────────────────────────────────────────────────────────────────────────


def rates(hh: dict) -> dict:
    niit = config.NIIT_RATE if hh["niit"] else 0.0
    return {"short_term_pct": round(hh["fed_ordinary"] + niit + hh["state_rate"], 2),
            "long_term_pct": round(hh["fed_ltcg"] + niit + hh["state_rate"], 2),
            "ordinary_pct": round(hh["fed_ordinary"] + hh["state_rate"], 2)}


def _tax(hh: dict, st: float, lt: float) -> float:
    """Tax on a year's net short- and long-term gains, after netting and the loss carryforward. A net loss offsets
    up to $3,000 of ordinary income (a negative tax)."""
    r = rates(hh)
    loss = hh["loss_carryforward"]
    for which in ("st", "lt"):
        if which == "st":
            use = min(max(st, 0), loss); st -= use
        else:
            use = min(max(lt, 0), loss); lt -= use
        loss -= use
    if st < 0 < lt:
        m = min(-st, lt); st += m; lt -= m
    if lt < 0 < st:
        m = min(-lt, st); lt += m; st -= m
    tax = max(st, 0) * r["short_term_pct"] / 100 + max(lt, 0) * r["long_term_pct"] / 100
    net_loss = -(min(st, 0) + min(lt, 0))
    return tax - min(3_000, net_loss) * r["ordinary_pct"] / 100


def index_of(book: Book, ticker: str) -> str:
    """Securities on the same index are substantially identical; a single stock is only identical to itself."""
    return book.secs[ticker]["index_tracked"] or ticker


# ── Lot ordering ─────────────────────────────────────────────────────────────────────────────────────────────


def _concentrated(book: Book) -> str | None:
    t = book.hh.get("concentrated_ticker") or None
    if t and book.ticker_values().get(t, 0) / book.investable() * 100 > config.CONCENTRATION_PCT:
        return t
    return None


def ordered_lots(book: Book, account_id: str, lots: list[dict]) -> list[dict]:
    """Tax-aware sale order for a taxable account: losses (short-term first), then the concentrated position if the
    IPS asks to reduce it, then long-term gains, short-term gains, and last short-term lots about to turn long-term,
    each with the highest cost basis (smallest gain per dollar) first. In an IRA or Roth order doesn't matter for
    tax, so the largest lots go first."""
    if not book.is_taxable(account_id):
        return sorted(lots, key=lambda l: -l["shares"] * book.price(l["ticker"]))
    conc = _concentrated(book)

    def key(l):
        p = book.price(l["ticker"])
        gpd = (p - l["cost_per_share"]) / p
        lt = config.AS_OF >= long_term_date(l["acquired"])
        days = (long_term_date(l["acquired"]) - config.AS_OF).days
        if gpd < 0:
            group = 0 if not lt else 1
        elif l["ticker"] == conc:
            group = 2
        elif lt:
            group = 3
        elif days > config.DEFER_WINDOW_DAYS:
            group = 4
        else:
            group = 5
        return (group, gpd)

    return sorted(lots, key=key)


# ── Checks on a list of trades ───────────────────────────────────────────────────────────────────────────────


def _norm_trades(trades: list[dict]) -> list[dict]:
    out = []
    for t in trades or []:
        t = dict(t)
        t["account_id"] = str(t.get("account_id", "")).strip().upper()
        t["ticker"] = str(t.get("ticker", "")).strip().upper()
        t["action"] = str(t.get("action", "")).strip().lower()
        try:
            t["shares"] = int(float(t.get("shares", 0)))
        except (TypeError, ValueError):
            t["shares"] = 0
        out.append(t)
    return out


def evaluate(household_id: str, trades: list[dict], _engine: dict | None = None) -> dict:
    """Apply trades to a copy of the household and report lots sold, realized gains, estimated tax, wash sales, drift
    before and after, and the approvals needed. Raises ValueError if a trade is invalid."""
    before = Book(household_id)
    after = before.copy()
    hh = before.hh
    trades = _norm_trades(trades)
    errors, warnings = [], []
    sales, buys = [], []

    for t in trades:
        if t["account_id"] not in before.accounts:
            errors.append(f"{t['account_id'] or '(blank)'} is not an account of {before.hid}")
        elif t["ticker"] not in before.secs:
            errors.append(f"Unknown security {t['ticker']}")
        elif t["action"] not in ("buy", "sell"):
            errors.append(f"Action must be buy or sell, not {t['action']!r}")
        elif t["shares"] <= 0:
            errors.append(f"{t['action']} {t['ticker']}: shares must be a positive whole number")
        elif t["ticker"] in hh["restricted"]:
            errors.append(f"{t['ticker']} is restricted for this household and cannot be traded. "
                          f"{hh['restriction_note']}")
    if errors:
        raise ValueError("; ".join(errors))

    for t in [x for x in trades if x["action"] == "sell"]:
        acct = after.accounts[t["account_id"]]
        held = [l for l in acct["lots"] if l["ticker"] == t["ticker"]]
        if t["shares"] > sum(l["shares"] for l in held):
            errors.append(f"Cannot sell {t['shares']:,} {t['ticker']} in {t['account_id']}: "
                          f"only {sum(l['shares'] for l in held):,} held")
            continue
        if t.get("lots"):
            plan = []
            for spec in t["lots"]:
                lot_id = (spec.get("lot_id") if isinstance(spec, dict) else spec) or ""
                lot = after.find_lot(str(lot_id).strip().upper())
                if lot is None or lot["account_id"] != t["account_id"] or lot["ticker"] != t["ticker"]:
                    errors.append(f"Lot {lot_id} is not a {t['ticker']} lot in {t['account_id']}")
                    continue
                n = int(spec.get("shares", lot["shares"])) if isinstance(spec, dict) else lot["shares"]
                plan.append((lot, min(n, lot["shares"])))
            if sum(n for _, n in plan) != t["shares"] and not errors:
                errors.append(f"Lots given for {t['ticker']} in {t['account_id']} add up to "
                              f"{sum(n for _, n in plan):,} shares, not {t['shares']:,}")
        else:
            plan, left = [], t["shares"]
            for lot in ordered_lots(after, t["account_id"], held):
                if left <= 0:
                    break
                n = min(left, lot["shares"]); plan.append((lot, n)); left -= n
        for lot, n in plan:
            p = after.price(lot["ticker"])
            sales.append({"account_id": t["account_id"], "ticker": lot["ticker"], "lot_id": lot["lot_id"],
                          "shares": n, "price": p, "proceeds": round(n * p, 2),
                          "cost_basis": round(n * lot["cost_per_share"], 2),
                          "gain": round(n * (p - lot["cost_per_share"]), 2),
                          "term": "long" if config.AS_OF >= long_term_date(lot["acquired"]) else "short",
                          "acquired": lot["acquired"].isoformat(),
                          "long_term_on": long_term_date(lot["acquired"]).isoformat(),
                          "taxable": after.is_taxable(t["account_id"]), "reason": t.get("reason", "")})
            after.sell_lot(lot, n)
    if errors:
        raise ValueError("; ".join(errors))
    for t in [x for x in trades if x["action"] == "buy"]:
        lot = after.buy(t["account_id"], t["ticker"], t["shares"])
        buys.append({"account_id": t["account_id"], "ticker": t["ticker"], "shares": t["shares"],
                     "price": lot["cost_per_share"], "amount": round(t["shares"] * lot["cost_per_share"], 2),
                     "lot_id": lot["lot_id"], "reason": t.get("reason", "")})
    for aid, a in after.accounts.items():
        if a["cash"] < -0.5:
            errors.append(f"{aid} would be overdrawn by ${-a['cash']:,.0f}: buys exceed cash plus sale proceeds")
        elif a["cash"] + 0.5 < after.reserved.get(aid, 0):
            warnings.append(f"{aid} keeps ${a['cash']:,.0f} cash, less than the ${after.reserved[aid]:,.0f} "
                            f"set aside for a scheduled withdrawal")
    if errors:
        raise ValueError("; ".join(errors))

    wash = wash_sales(before, after, sales, buys)
    disallowed = {}
    for f in wash["findings"]:
        for lot_id, amt in f.get("by_lot", {}).items():
            disallowed[lot_id] = disallowed.get(lot_id, 0) + amt
    st = lt = 0.0
    for s in sales:
        if not s["taxable"]:
            continue
        g = s["gain"] + (disallowed.get(s["lot_id"], 0) if s["gain"] < 0 else 0)
        s["disallowed_loss"] = round(disallowed.get(s["lot_id"], 0), 2) if s["gain"] < 0 else 0
        s["recognized_gain"] = round(min(g, 0) if s["gain"] < 0 else g, 2)
        if s["term"] == "short":
            st += s["recognized_gain"]
        else:
            lt += s["recognized_gain"]
    ytd_st, ytd_lt = hh["realized_ytd_st"], hh["realized_ytd_lt"]
    est_tax = _tax(hh, ytd_st + st, ytd_lt + lt) - _tax(hh, ytd_st, ytd_lt)
    r = rates(hh)
    harvested = -sum(s["recognized_gain"] for s in sales if s["taxable"] and s["gain"] < 0)

    deferrable = []
    for s in sales:
        if s["taxable"] and s["term"] == "short" and s["gain"] > 0:
            days = (long_term_date(date.fromisoformat(s["acquired"])) - config.AS_OF).days
            if days <= config.DEFER_WINDOW_DAYS:
                deferrable.append({"lot_id": s["lot_id"], "ticker": s["ticker"], "gain": s["gain"],
                                   "long_term_on": s["long_term_on"], "days": days,
                                   "saving_if_deferred": round(s["gain"] * (r["short_term_pct"] - r["long_term_pct"]) / 100, 2)})
    if deferrable:
        warnings.append("Short-term gains that turn long-term within 30 days would be realized: "
                        + "; ".join(f"{d['lot_id']} ({d['ticker']}) on {d['long_term_on']}, waiting saves about "
                                    f"${d['saving_if_deferred']:,.0f}" for d in deferrable))

    budget = hh["gains_budget"]
    budget_view = None
    if budget is not None:
        used = ytd_st + ytd_lt + st + lt
        budget_view = {"annual_budget": budget, "realized_ytd": ytd_st + ytd_lt, "this_plan": round(st + lt, 2),
                       "remaining_after": round(budget - used, 2)}
        if used > budget + 1:
            warnings.append(f"Realized gains this year would be ${used:,.0f}, over the IPS budget of ${budget:,.0f}")

    drift_before, drift_after = before.drift(), after.drift()
    residual = [d for d in drift_after if d["breach"]]
    if residual and (trades or (_engine or {}).get("triggered")):
        warnings.append("Still outside the band after these trades: " + ", ".join(
            f"{d['label']} {d['drift_pp']:+.1f} pp (band ±{d['band_pp']:.1f})" for d in residual))
    warnings += [f["message"] for f in wash["findings"]]
    warnings += wash["upcoming"]

    conc_sold = []
    tv = before.ticker_values()
    for s in sales:
        share = tv.get(s["ticker"], 0) / before.investable() * 100
        if before.secs[s["ticker"]]["kind"] == "stock" and share > config.CONCENTRATION_PCT and s["ticker"] not in conc_sold:
            conc_sold.append(s["ticker"])
    principal_reasons = []
    if est_tax > config.SECOND_APPROVAL_TAX_USD:
        principal_reasons.append(f"estimated tax ${est_tax:,.0f} is over ${config.SECOND_APPROVAL_TAX_USD:,}")
    for t in conc_sold:
        principal_reasons.append(f"sells {t}, a concentrated position over {config.CONCENTRATION_PCT:.0f}% of the household")

    def agg(rows, key_amt):
        out = {}
        for x in rows:
            k = (x["account_id"], x["ticker"])
            o = out.setdefault(k, {"account_id": x["account_id"], "ticker": x["ticker"], "shares": 0,
                                   "price": x["price"], "amount": 0.0, "reasons": set(), "lots": []})
            o["shares"] += x["shares"]; o["amount"] += x[key_amt]
            if x.get("reason"):
                o["reasons"].add(x["reason"])
            if "lot_id" in x and key_amt == "proceeds":
                o["lots"].append({k2: x[k2] for k2 in ("lot_id", "shares", "cost_basis", "gain", "term", "acquired")})
        return out

    trade_rows = []
    for action, rows, amt in (("sell", sales, "proceeds"), ("buy", buys, "amount")):
        for o in agg(rows, amt).values():
            sec = before.secs[o["ticker"]]
            row = {"action": action, "account_id": o["account_id"],
                   "account_type": before.accounts[o["account_id"]]["type"], "ticker": o["ticker"],
                   "name": sec["name"], "asset_class": sec["asset_class"], "shares": o["shares"],
                   "price": o["price"], "amount": round(o["amount"], 2), "reason": ", ".join(sorted(o["reasons"]))}
            if action == "sell":
                row["lots"] = o["lots"]
                row["realized_gain"] = (round(sum(l["gain"] for l in o["lots"]), 2)
                                        if before.is_taxable(o["account_id"]) else None)
            trade_rows.append(row)
    trade_rows.sort(key=lambda r: (r["account_id"], r["action"] != "sell", r["ticker"]))

    gross_sells = sum(s["proceeds"] for s in sales)
    return {
        "household_id": before.hid, "household": hh["name"], "model": hh["model"],
        "as_of": config.AS_OF.isoformat(), "prices_as_of": config.PRICE_DATE.isoformat(),
        "household_value": round(before.total(), 2),
        "trades": trade_rows, "trade_count": len(trade_rows),
        "turnover_usd": round(gross_sells + sum(b["amount"] for b in buys), 2),
        "tax": {"short_term_gains": round(st, 2), "long_term_gains": round(lt, 2), "losses_harvested": round(harvested, 2),
                "wash_sale_disallowed": round(sum(disallowed.values()), 2),
                "estimated_tax": round(est_tax, 2), "rates": r,
                "realized_ytd": {"short_term": ytd_st, "long_term": ytd_lt},
                "note": "Estimate of the change in this year's federal and state tax from these trades, after "
                        "netting with gains already realized this year. Confirm with the client's tax adviser."},
        "gains_budget": budget_view,
        "drift_before": drift_before, "drift_after": drift_after,
        "max_drift_before_pp": round(max(abs(d["drift_pp"]) for d in drift_before), 2),
        "max_drift_after_pp": round(max(abs(d["drift_pp"]) for d in drift_after), 2),
        "breaches_before": [d["asset_class"] for d in drift_before if d["breach"]],
        "breaches_after": [d["asset_class"] for d in residual],
        "wash_sales": wash["findings"], "upcoming_conflicts": wash["upcoming"],
        "deferral_opportunities": deferrable,
        "approvals": {"advisor": True, "supervising_principal": bool(principal_reasons),
                      "principal_reasons": principal_reasons, "client_consent": not hh["discretionary"]},
        "warnings": warnings,
        "cash_after": {aid: round(a["cash"], 2) for aid, a in after.accounts.items()},
        **({"engine": _engine} if _engine else {}),
    }


def wash_sales(before: Book, after: Book, sales: list[dict], buys: list[dict]) -> dict:
    """Simplified wash-sale check across every account in the household. A loss on a taxable sale is disallowed
    for as many shares as were bought of a substantially identical security (same index) in the 30 days before
    or after: recent lots still held after the plan, buys in the plan, and scheduled automatic purchases. A loss
    washed by a purchase in an IRA or Roth is lost permanently; otherwise it is added to the new shares' basis."""
    findings, upcoming = [], []
    window_start = config.AS_OF - timedelta(days=config.WASH_WINDOW_DAYS)
    window_end = config.AS_OF + timedelta(days=config.WASH_WINDOW_DAYS)
    loss_sales = [s for s in sales if s["taxable"] and s["gain"] < 0]
    by_index: dict[str, list[dict]] = {}
    for s in loss_sales:
        by_index.setdefault(index_of(before, s["ticker"]), []).append(s)
    for idx, group in by_index.items():
        repl = []
        for aid, a in after.accounts.items():
            for l in a["lots"]:
                if index_of(after, l["ticker"]) == idx and window_start <= l["acquired"] <= config.AS_OF:
                    what = "bought in this plan" if l["lot_id"].startswith("NEW-") else f"bought {l['acquired']:%d %b %Y}"
                    repl.append({"shares": l["shares"], "account_id": aid, "ticker": l["ticker"], "what": what,
                                 "permanent": a["type"] in TAX_ADVANTAGED})
        for s in scheduled():
            if s["account_id"] in after.accounts and s["ticker"] and s["action"] == "auto_invest" \
                    and index_of(after, s["ticker"]) == idx and config.AS_OF < s["date"] <= window_end:
                acct_type = after.accounts[s["account_id"]]["type"]
                repl.append({"shares": int(s["amount"] // after.price(s["ticker"])), "account_id": s["account_id"],
                             "ticker": s["ticker"], "what": f"scheduled {s['action'].replace('_', ' ')} on {s['date']:%d %b %Y}",
                             "permanent": acct_type in TAX_ADVANTAGED, "scheduled": True})
        queue = [dict(s) for s in group]
        for r in repl:
            left = r["shares"]
            by_lot, total = {}, 0.0
            for s in queue:
                if left <= 0:
                    break
                if s["shares"] <= 0:
                    continue
                n = min(left, s["shares"])
                per = -s["gain"] / s["shares"] if s["shares"] else 0
                amt = round(per * n, 2)
                by_lot[s["lot_id"]] = by_lot.get(s["lot_id"], 0) + amt
                total += amt
                s["gain"] += per * n
                s["shares"] -= n
                left -= n
            if total > 0:
                tickers = ", ".join(sorted({s["ticker"] for s in group}))
                fate = ("lost permanently because the purchase is in a tax-advantaged account" if r["permanent"]
                        else "deferred into the basis of the new shares")
                msg = (f"Wash sale: the loss on {tickers} is disallowed on {r['shares'] - left:,} shares "
                       f"(${total:,.0f}) because of {r['shares']:,} {r['ticker']} {r['what']} in {r['account_id']}; "
                       f"{fate}.")
                if r.get("scheduled"):
                    msg += " Pause or redirect that purchase to a fund on a different index to keep the loss."
                findings.append({"index": idx, "replacement": r, "disallowed": round(total, 2), "by_lot": by_lot,
                                 "permanent": r["permanent"], "message": msg})
    # Buying back into an index sold at a loss in the last 30 days washes that earlier loss.
    for b in buys:
        idx = index_of(before, b["ticker"])
        for t in transactions():
            if t["account_id"] in before.accounts and t["action"] == "sell" and (t["realized_gain"] or 0) < 0 \
                    and t["ticker"] and index_of(before, t["ticker"]) == idx and window_start <= t["date"] < config.AS_OF:
                frac = min(1.0, b["shares"] / t["shares"]) if t["shares"] else 1.0
                amt = round(-t["realized_gain"] * frac, 2)
                findings.append({"index": idx, "replacement": {"account_id": b["account_id"], "ticker": b["ticker"],
                                                               "what": "bought in this plan", "shares": b["shares"]},
                                 "disallowed": amt, "by_lot": {}, "permanent": after.accounts[b["account_id"]]["type"] in TAX_ADVANTAGED,
                                 "message": f"Wash sale: buying {b['shares']:,} {b['ticker']} washes about ${amt:,.0f} of the "
                                            f"loss realized selling {t['ticker']} on {t['date']:%d %b %Y}. Use a fund on a "
                                            f"different index."})
    return {"findings": findings, "upcoming": upcoming}


# ── The planner ──────────────────────────────────────────────────────────────────────────────────────────────


class _Planner:
    def __init__(self, household_id, harvest, defer_short_term, gains_budget, blocked):
        self.book = Book(household_id)
        self.hh = self.book.hh
        self.harvest, self.defer = harvest, defer_short_term
        budget = gains_budget if gains_budget is not None else self.hh["gains_budget"]
        self.budget_left = (budget - self.hh["realized_ytd_st"] - self.hh["realized_ytd_lt"]) if budget is not None else None
        self.blocked = set(blocked)   # indexes that must not be bought (sold at a loss in the plan or recently)
        self.raw: list[dict] = []
        self.notes: list[str] = []
        self.deferred: dict[str, dict] = {}
        self.budget_hit = False
        self.loss_indexes: set[str] = set()
        win = config.AS_OF - timedelta(days=config.WASH_WINDOW_DAYS)
        for t in transactions():
            if t["account_id"] in self.book.accounts and t["action"] == "sell" and (t["realized_gain"] or 0) < 0 \
                    and t["ticker"] and t["date"] >= win:
                self.blocked.add(index_of(self.book, t["ticker"]))

    # selling
    def sell_lot(self, lot, n, reason):
        b = self.book
        gain = n * (b.price(lot["ticker"]) - lot["cost_per_share"])
        if b.is_taxable(lot["account_id"]):
            if self.budget_left is not None:
                self.budget_left -= gain
            if gain < 0:
                self.loss_indexes.add(index_of(b, lot["ticker"]))
        self.raw.append({"account_id": lot["account_id"], "ticker": lot["ticker"], "action": "sell", "shares": n,
                         "lot_id": lot["lot_id"], "reason": reason})
        return b.sell_lot(lot, n)

    def sell_class(self, account_id, asset_class, amount, reason, only_ticker=None):
        b = self.book
        acct = b.accounts[account_id]
        lots = [l for l in acct["lots"] if b.asset_class(l["ticker"]) == asset_class
                and l["ticker"] not in self.hh["restricted"] and (only_ticker is None or l["ticker"] == only_ticker)]
        raised = 0.0
        for lot in ordered_lots(b, account_id, lots):
            left = amount - raised
            if left < config.MIN_TRADE_USD / 2:
                break
            p = b.price(lot["ticker"])
            n = min(lot["shares"], math.ceil(left / p))
            if b.is_taxable(account_id):
                gain_ps = p - lot["cost_per_share"]
                lt_on = long_term_date(lot["acquired"])
                days = (lt_on - config.AS_OF).days
                if gain_ps > 0 and days > 0 and days <= config.DEFER_WINDOW_DAYS and self.defer:
                    r = rates(self.hh)
                    d = self.deferred.setdefault(lot["lot_id"], {"lot_id": lot["lot_id"], "ticker": lot["ticker"],
                                                                 "account_id": account_id, "long_term_on": lt_on.isoformat(),
                                                                 "days": days, "shares": 0, "gain": 0.0})
                    d["shares"] = max(d["shares"], n)
                    d["gain"] = round(d["shares"] * gain_ps, 2)
                    d["saving_if_deferred"] = round(d["gain"] * (r["short_term_pct"] - r["long_term_pct"]) / 100, 2)
                    continue
                if gain_ps > 0 and self.budget_left is not None:
                    n = min(n, max(0, int(self.budget_left // gain_ps)))
                    if n == 0:
                        self.budget_hit = True
                        continue
            if n * p < config.MIN_TRADE_USD and n < lot["shares"]:
                continue
            raised += self.sell_lot(lot, n, reason)
        return raised

    # buying
    def pick_ticker(self, account_id, asset_class):
        b = self.book
        if asset_class == "bonds" and b.is_taxable(account_id) and self.hh["fed_ordinary"] >= 32:
            choice = "MUNX"
        else:
            choice = next(t for t, s in b.secs.items() if s["asset_class"] == asset_class and s["role"] == "primary")
        if index_of(b, choice) in self.blocked:
            alt = b.secs[choice]["replacement"]
            if alt and index_of(b, alt) not in self.blocked:
                return choice, alt
            return choice, None
        return choice, choice

    def buy_class(self, account_id, asset_class, amount, reason):
        if asset_class == "cash" or amount < config.MIN_TRADE_USD:
            return 0.0
        b = self.book
        wanted, ticker = self.pick_ticker(account_id, asset_class)
        if ticker is None:
            self.notes.append(f"No {config.CLASS_LABEL[asset_class]} fund could be bought in {account_id} without a wash sale.")
            return 0.0
        if ticker != wanted:
            self.notes.append(f"Bought {ticker} instead of {wanted} in {account_id}: {wanted} tracks an index sold at a "
                              f"loss in the last 30 days or in this plan, so buying it would be a wash sale.")
        n = int(amount // b.price(ticker))
        if n * b.price(ticker) < config.MIN_TRADE_USD:
            return 0.0
        b.buy(account_id, ticker, n)
        self.raw.append({"account_id": account_id, "ticker": ticker, "action": "buy", "shares": n, "reason": reason})
        return n * b.price(ticker)

    # steps
    def raise_reserves(self):
        b = self.book
        for aid, need in b.reserved.items():
            short = need - b.accounts[aid]["cash"]
            if short <= 0:
                continue
            gaps = {d["asset_class"]: d["gap_value"] for d in b.drift()}
            for c in sorted([c for c in config.ASSET_CLASSES if c != "cash"], key=lambda c: gaps[c]):
                if short <= 0:
                    break
                short -= self.sell_class(aid, c, short, "cash for withdrawal")
            self.notes.append(f"Set aside ${need:,.0f} in {aid} for the scheduled withdrawal.")

    def harvest_swaps(self):
        b = self.book
        for aid, acct in b.accounts.items():
            if not b.is_taxable(aid):
                continue
            for ticker in sorted({l["ticker"] for l in acct["lots"]}):
                sec = b.secs[ticker]
                if sec["kind"] != "etf" or ticker in self.hh["restricted"] or not sec["replacement"]:
                    continue
                alt = sec["replacement"]
                if index_of(b, alt) in self.blocked or index_of(b, alt) == index_of(b, ticker):
                    continue
                p = b.price(ticker)
                tlots = [l for l in acct["lots"] if l["ticker"] == ticker]
                losers = [l for l in tlots if (p - l["cost_per_share"]) * l["shares"] <= -config.HARVEST_MIN_LOSS_USD
                          and (l["cost_per_share"] - p) / l["cost_per_share"] * 100 >= config.HARVEST_MIN_LOSS_PCT]
                if not losers:
                    continue
                # Recent purchases of the same fund in this account would wash the loss: sell them in the same swap.
                recent = [l for l in tlots if l not in losers and
                          l["acquired"] >= config.AS_OF - timedelta(days=config.WASH_WINDOW_DAYS)]
                to_sell = losers + recent
                loss = -sum((p - l["cost_per_share"]) * l["shares"] for l in to_sell)
                proceeds = 0.0
                for l in list(to_sell):
                    proceeds += self.sell_lot(l, l["shares"], "tax-loss harvest")
                self.blocked.add(index_of(b, ticker))
                n = int(proceeds // b.price(alt))
                if n:
                    b.buy(aid, alt, n)
                    self.raw.append({"account_id": aid, "ticker": alt, "action": "buy", "shares": n,
                                     "reason": "tax-loss harvest"})
                self.notes.append(f"Harvest swap in {aid}: sold {ticker} lots with ${loss:,.0f} of losses and bought "
                                  f"{alt} (a different index in the same asset class) with the proceeds.")

    def rebalance(self):
        b = self.book
        needs = {d["asset_class"]: d["gap_value"] for d in b.drift()}
        order = sorted(b.accounts, key=lambda a: (b.is_taxable(a), -sum(l["shares"] * b.price(l["ticker"])
                                                                         for l in b.accounts[a]["lots"])))
        for aid in order:
            acct = b.accounts[aid]
            under_total = sum(v for v in needs.values() if v > config.MIN_TRADE_USD)
            if under_total <= 0:
                break
            remaining, raised = under_total, 0.0
            for c in sorted([c for c, v in needs.items() if v < -config.MIN_TRADE_USD], key=lambda c: needs[c]):
                if remaining < config.MIN_TRADE_USD:
                    break
                want = min(-needs[c], remaining)
                if c == "cash":
                    got = max(0.0, min(want, acct["cash"] - b.reserved.get(aid, 0.0)))
                else:
                    got = self.sell_class(aid, c, want, "rebalance")
                needs[c] += got; remaining -= got; raised += got
            spend = min(raised, acct["cash"] - b.reserved.get(aid, 0.0))
            for d in sorted([c for c, v in needs.items() if v > 0], key=lambda c: -needs[c]):
                if spend < config.MIN_TRADE_USD:
                    break
                amt = min(needs[d], spend)
                got = amt if d == "cash" else self.buy_class(aid, d, amt, "rebalance")
                needs[d] -= got; spend -= got

    def concentration_swaps(self):
        """If the IPS asks to reduce a concentrated stock and gains budget is left, sell more of it (highest cost
        basis first) and put the proceeds in the asset class's index fund, so the allocation stays the same."""
        b = self.book
        conc = _concentrated(b)
        if not conc or self.budget_left is None or self.budget_left < config.MIN_TRADE_USD:
            return
        sold = 0.0
        for aid, acct in b.accounts.items():
            if not b.is_taxable(aid):
                continue
            lots = [l for l in acct["lots"] if l["ticker"] == conc]
            cash0 = acct["cash"]
            sold_here = self.sell_class(aid, b.asset_class(conc), sum(l["shares"] for l in lots) * b.price(conc),
                                        "reduce concentration", only_ticker=conc) if lots else 0.0
            if sold_here:
                self.buy_class(aid, b.asset_class(conc), acct["cash"] - max(cash0, b.reserved.get(aid, 0.0)),
                               "reduce concentration")
                sold += sold_here
        if sold:
            share = b.ticker_values().get(conc, 0) / b.investable() * 100
            self.notes.append(f"Used the rest of this year's gains budget to sell another ${sold:,.0f} of {conc} into "
                              f"the index fund. {conc} would be {share:.1f}% of the household, against an IPS limit "
                              f"of {config.CONCENTRATION_PCT:.0f}%. The budget resets on 1 Jan 2027, "
                              f"{(date(2027, 1, 1) - config.AS_OF).days} days from now.")

    def trades(self) -> list[dict]:
        merged: dict[tuple, dict] = {}
        for r in self.raw:
            k = (r["account_id"], r["ticker"], r["action"])
            m = merged.setdefault(k, {"account_id": r["account_id"], "ticker": r["ticker"], "action": r["action"],
                                      "shares": 0, "lots": [], "reasons": []})
            m["shares"] += r["shares"]
            if r["reason"] not in m["reasons"]:
                m["reasons"].append(r["reason"])
            if r["action"] == "sell":
                m["lots"].append({"lot_id": r["lot_id"], "shares": r["shares"]})
        out = []
        for m in merged.values():
            t = {"account_id": m["account_id"], "ticker": m["ticker"], "action": m["action"], "shares": m["shares"],
                 "reason": ", ".join(m["reasons"])}
            if m["lots"]:
                lots = {}
                for l in m["lots"]:
                    lots[l["lot_id"]] = lots.get(l["lot_id"], 0) + l["shares"]
                t["lots"] = [{"lot_id": k, "shares": v} for k, v in lots.items()]
            out.append(t)
        # Net out a buy and a sell of the same fund in the same account (can happen after a harvest swap).
        return [t for t in out if t["shares"] > 0]


def propose(household_id: str, harvest: bool = True, defer_short_term: bool = True,
            gains_budget: float | None = None, force: bool = False) -> dict:
    """Build a tax-aware rebalancing plan for a household and evaluate it. Nothing is saved or traded."""
    blocked: set[str] = set()
    for _ in range(3):
        p = _Planner(household_id, harvest, defer_short_term, gains_budget, blocked)
        drift0 = p.book.drift()
        breaches = [d for d in drift0 if d["breach"]]
        short = {a: v - p.book.accounts[a]["cash"] for a, v in p.book.reserved.items() if v > p.book.accounts[a]["cash"]}
        p.raise_reserves()
        if harvest:
            p.harvest_swaps()
        trigger = bool(breaches or short or force)
        if trigger:
            p.rebalance()
        p.concentration_swaps()
        bought = {index_of(p.book, r["ticker"]) for r in p.raw if r["action"] == "buy"}
        clash = (bought & p.loss_indexes) - blocked
        if not clash:
            break
        blocked |= clash
    trades = p.trades()
    if not trigger:
        p.notes.insert(0, "Every asset class is inside its tolerance band and no cash is needed, so no rebalancing "
                          "trade is proposed.")
    if p.budget_hit:
        p.notes.append("The household's annual realized-gains budget stopped further sales in taxable accounts.")
    for d in p.deferred.values():
        p.notes.append(f"Held back {d['shares']:,} {d['ticker']} in {d['account_id']} (lot {d['lot_id']}): it turns "
                       f"long-term on {d['long_term_on']}, in {d['days']} days. Selling now would realize "
                       f"${d['gain']:,.0f} of short-term gain; waiting saves about ${d['saving_if_deferred']:,.0f}.")
    if p.hh["restricted"]:
        p.notes.append(f"Not traded: {', '.join(p.hh['restricted'])} (restricted). {p.hh['restriction_note']}")
    engine = {"options": {"harvest": harvest, "defer_short_term": defer_short_term,
                          "gains_budget": gains_budget if gains_budget is not None else p.hh["gains_budget"],
                          "force": force},
              "triggered": trigger, "breaches_at_start": [d["asset_class"] for d in breaches],
              "cash_needed_for_withdrawals": short, "notes": p.notes,
              "deferred_lots": list(p.deferred.values()), "gains_budget_reached": p.budget_hit,
              "proposed_trades": trades}
    return evaluate(household_id, trades, _engine=engine)
