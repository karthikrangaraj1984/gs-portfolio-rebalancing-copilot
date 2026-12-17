"""Loads the synthetic book from data/seed/ (run `python -m rebal.generate` to rebuild it)."""
from __future__ import annotations

import csv
from datetime import date
from functools import lru_cache

from . import config


def _read(name: str) -> list[dict]:
    path = config.SEED_DIR / f"{name}.csv"
    if not path.exists():
        from .generate import write
        write(config.SEED_DIR)
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _num(x, cast=float):
    return cast(x) if x not in ("", None) else None


def _bool(x) -> bool:
    return str(x).strip().lower() in ("true", "1", "yes")


@lru_cache(maxsize=None)
def securities() -> dict[str, dict]:
    out = {}
    for r in _read("securities"):
        r["price"] = float(r["price"])
        r["expense_ratio_pct"] = _num(r["expense_ratio_pct"])
        out[r["ticker"]] = r
    return out


@lru_cache(maxsize=None)
def models() -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for r in _read("models"):
        out.setdefault(r["model"], {})[r["asset_class"]] = float(r["target_pct"])
    return out


@lru_cache(maxsize=None)
def households() -> dict[str, dict]:
    out = {}
    for r in _read("households"):
        r["discretionary"] = _bool(r["discretionary"])
        r["niit"] = _bool(r["niit"])
        for k in ("fed_ordinary", "fed_ltcg", "state_rate", "loss_carryforward", "realized_ytd_st", "realized_ytd_lt"):
            r[k] = float(r[k] or 0)
        r["gains_budget"] = _num(r["gains_budget"])
        r["restricted"] = [t for t in r["restricted"].split(";") if t]
        out[r["household_id"]] = r
    return out


@lru_cache(maxsize=None)
def accounts() -> dict[str, dict]:
    out = {}
    for r in _read("accounts"):
        r["cash"] = float(r["cash"])
        out[r["account_id"]] = r
    return out


@lru_cache(maxsize=None)
def lots() -> list[dict]:
    rows = _read("lots")
    for r in rows:
        r["shares"] = int(r["shares"])
        r["cost_per_share"] = float(r["cost_per_share"])
        r["acquired"] = date.fromisoformat(r["acquired"])
    return rows


@lru_cache(maxsize=None)
def transactions() -> list[dict]:
    rows = _read("transactions")
    for r in rows:
        r["date"] = date.fromisoformat(r["date"])
        r["shares"] = _num(r["shares"])
        r["price"] = _num(r["price"])
        r["amount"] = _num(r["amount"])
        r["realized_gain"] = _num(r["realized_gain"])
    return rows


@lru_cache(maxsize=None)
def scheduled() -> list[dict]:
    rows = _read("scheduled")
    for r in rows:
        r["date"] = date.fromisoformat(r["date"])
        r["amount"] = float(r["amount"])
    return rows


def household(household_id: str) -> dict:
    hid = (household_id or "").strip().upper()
    hh = households().get(hid)
    if hh is None:
        raise LookupError(f"No household {household_id}. Known: {', '.join(households())}")
    return hh


def household_accounts(household_id: str) -> list[dict]:
    hid = household(household_id)["household_id"]
    return [a for a in accounts().values() if a["household_id"] == hid]


def security(ticker: str) -> dict:
    t = (ticker or "").strip().upper()
    if t not in securities():
        raise LookupError(f"No security {ticker}")
    return securities()[t]


def price(ticker: str) -> float:
    return security(ticker)["price"]
