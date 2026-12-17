"""A household's book: accounts, cash and tax lots at current prices, and its drift from the target model."""
from __future__ import annotations

import copy
from datetime import date, timedelta

from . import config
from .data import household, household_accounts, lots as all_lots, models, scheduled, securities

TAX_ADVANTAGED = ("ira", "roth")


def long_term_date(acquired: date) -> date:
    """First sale date that counts as long-term: held more than one year."""
    try:
        anniversary = acquired.replace(year=acquired.year + 1)
    except ValueError:  # 29 Feb
        anniversary = acquired.replace(year=acquired.year + 1, day=28)
    return anniversary + timedelta(days=1)


def is_long_term(acquired: date, sale: date = config.AS_OF) -> bool:
    return sale >= long_term_date(acquired)


def band_pp(target_pct: float) -> float:
    """Tolerance band in percentage points (5/25 rule with a 1-point floor)."""
    return max(config.BAND_FLOOR_PP, min(config.BAND_ABS_PP, config.BAND_REL * target_pct))


def reserved_cash(household_id: str) -> dict[str, dict]:
    """Withdrawals scheduled in the next 30 days. Their cash is set aside and not invested."""
    accts = {a["account_id"] for a in household_accounts(household_id)}
    out = {}
    for s in scheduled():
        if s["account_id"] in accts and s["action"] == "withdrawal" and \
                config.AS_OF <= s["date"] <= config.AS_OF + timedelta(days=30):
            r = out.setdefault(s["account_id"], {"amount": 0.0, "notes": []})
            r["amount"] += s["amount"]
            r["notes"].append(f"{s['note']} ({s['date']:%d %b %Y})")
    return out


class Book:
    """A mutable copy of a household's positions, so a plan can be applied and measured."""

    def __init__(self, household_id: str):
        self.hh = household(household_id)
        self.hid = self.hh["household_id"]
        self.secs = securities()
        self.accounts = {a["account_id"]: {**a, "lots": []} for a in household_accounts(self.hid)}
        for lot in all_lots():
            if lot["account_id"] in self.accounts:
                self.accounts[lot["account_id"]]["lots"].append(dict(lot))
        self.reserved = {k: v["amount"] for k, v in reserved_cash(self.hid).items()}
        self.targets = models()[self.hh["model"]]
        self._new = 0

    def copy(self) -> "Book":
        return copy.deepcopy(self)

    def price(self, ticker: str) -> float:
        return self.secs[ticker]["price"]

    def asset_class(self, ticker: str) -> str:
        return self.secs[ticker]["asset_class"]

    def is_taxable(self, account_id: str) -> bool:
        return self.accounts[account_id]["type"] not in TAX_ADVANTAGED

    # ── valuation ────────────────────────────────────────────────────────────────────────────────────────────
    def lot_view(self, lot: dict) -> dict:
        p = self.price(lot["ticker"])
        mv = lot["shares"] * p
        cost = lot["shares"] * lot["cost_per_share"]
        lt_date = long_term_date(lot["acquired"])
        return {"lot_id": lot["lot_id"], "account_id": lot["account_id"], "ticker": lot["ticker"],
                "asset_class": self.asset_class(lot["ticker"]), "shares": lot["shares"],
                "cost_per_share": lot["cost_per_share"], "acquired": lot["acquired"].isoformat(),
                "price": p, "market_value": round(mv, 2), "cost_basis": round(cost, 2),
                "unrealized_gain": round(mv - cost, 2),
                "unrealized_pct": round((p / lot["cost_per_share"] - 1) * 100, 1) if lot["cost_per_share"] else None,
                "term": "long" if is_long_term(lot["acquired"]) else "short",
                "long_term_on": None if is_long_term(lot["acquired"]) else lt_date.isoformat(),
                "days_to_long_term": max(0, (lt_date - config.AS_OF).days)}

    def total(self) -> float:
        return sum(a["cash"] + sum(l["shares"] * self.price(l["ticker"]) for l in a["lots"])
                   for a in self.accounts.values())

    def investable(self) -> float:
        return self.total() - sum(self.reserved.values())

    def class_values(self) -> dict[str, float]:
        vals = {c: 0.0 for c in config.ASSET_CLASSES}
        for a in self.accounts.values():
            vals["cash"] += a["cash"] - self.reserved.get(a["account_id"], 0.0)
            for l in a["lots"]:
                vals[self.asset_class(l["ticker"])] += l["shares"] * self.price(l["ticker"])
        return vals

    def ticker_values(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for a in self.accounts.values():
            for l in a["lots"]:
                out[l["ticker"]] = out.get(l["ticker"], 0.0) + l["shares"] * self.price(l["ticker"])
        return out

    def drift(self) -> list[dict]:
        vals, inv = self.class_values(), self.investable()
        rows = []
        for c in config.ASSET_CLASSES:
            w = vals[c] / inv * 100 if inv else 0.0
            t = self.targets.get(c, 0.0)
            band = band_pp(t)
            rows.append({"asset_class": c, "label": config.CLASS_LABEL[c], "value": round(vals[c], 2),
                         "weight_pct": round(w, 2), "target_pct": t, "drift_pp": round(w - t, 2),
                         "band_pp": round(band, 2), "breach": abs(w - t) > band + 1e-9,
                         "target_value": round(inv * t / 100, 2), "gap_value": round(inv * t / 100 - vals[c], 2)})
        return rows

    # ── changes ──────────────────────────────────────────────────────────────────────────────────────────────
    def sell_lot(self, lot: dict, shares: int) -> float:
        shares = min(int(shares), lot["shares"])
        lot["shares"] -= shares
        acct = self.accounts[lot["account_id"]]
        proceeds = shares * self.price(lot["ticker"])
        acct["cash"] += proceeds
        acct["lots"] = [l for l in acct["lots"] if l["shares"] > 0]
        return proceeds

    def buy(self, account_id: str, ticker: str, shares: int) -> dict:
        self._new += 1
        p = self.price(ticker)
        lot = {"lot_id": f"NEW-{self._new:02d}", "account_id": account_id, "ticker": ticker, "shares": int(shares),
               "cost_per_share": p, "acquired": config.AS_OF}
        self.accounts[account_id]["lots"].append(lot)
        self.accounts[account_id]["cash"] -= shares * p
        return lot

    def find_lot(self, lot_id: str) -> dict | None:
        for a in self.accounts.values():
            for l in a["lots"]:
                if l["lot_id"] == lot_id:
                    return l
        return None
