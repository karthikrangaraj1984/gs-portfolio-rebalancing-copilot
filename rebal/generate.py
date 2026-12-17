"""Builds the synthetic book in data/seed/: securities, model portfolios, eight client households, their accounts,
tax lots, recent transactions and scheduled cash flows.

    python -m rebal.generate

Everything is invented. The funds are generic index funds with made-up tickers, and each household is built to
show one part of tax-aware rebalancing (see the README). The output is deterministic."""
from __future__ import annotations

import csv
from datetime import date, timedelta

from . import config

# ── Securities ────────────────────────────────────────────────────────────────────────────────────────────────
# Funds that track the same index are "substantially identical" under the firm's wash-sale policy; a fund on a
# different index in the same asset class is an acceptable replacement.
SECURITIES = [
    # ticker, name, asset class, index tracked, expense ratio %, price, kind, role, replacement
    ("ULCX", "US Large Cap 500 Index ETF", "us_large", "US Large Cap 500", 0.03, 612.40, "etf", "primary", "UTMK"),
    ("ULCV", "US Large Cap 500 Index Fund (second issuer)", "us_large", "US Large Cap 500", 0.04, 305.10, "etf", "", "UTMK"),
    ("UTMK", "US Total Market Index ETF", "us_large", "US Total Market", 0.03, 318.75, "etf", "alternate", "ULCX"),
    ("USCX", "US Small Cap 2000 Index ETF", "us_small", "US Small Cap 2000", 0.05, 241.30, "etf", "primary", "USCB"),
    ("USCB", "US Small Cap 600 Index ETF", "us_small", "US Small Cap 600", 0.06, 118.60, "etf", "alternate", "USCX"),
    ("IDVX", "Developed Markets ex-US Index ETF", "intl_dev", "Developed ex-US Large/Mid", 0.05, 58.20, "etf", "primary", "IDVA"),
    ("IDVA", "International Developed All-Cap ETF", "intl_dev", "Developed ex-US All Cap", 0.06, 41.90, "etf", "alternate", "IDVX"),
    ("EMKX", "Emerging Markets Index ETF", "emerging", "Emerging Markets A", 0.09, 44.10, "etf", "primary", "EMKB"),
    ("EMKB", "Emerging Markets Broad ETF", "emerging", "Emerging Markets All Cap B", 0.08, 52.30, "etf", "alternate", "EMKX"),
    ("AGGX", "US Aggregate Bond Index ETF", "bonds", "US Aggregate Bond", 0.03, 98.40, "etf", "primary", "AGGT"),
    ("AGGT", "US Total Bond Market ETF", "bonds", "US Total Bond Market", 0.04, 73.20, "etf", "alternate", "AGGX"),
    ("MUNX", "National Municipal Bond ETF (federally tax-exempt)", "bonds", "National Municipal Bond", 0.05, 107.80, "etf", "tax_exempt", "AGGX"),
    ("KVRA", "Kovara Systems Inc. (single stock)", "us_large", "", None, 186.50, "stock", "", ""),
    ("BLTN", "Beltane Therapeutics Inc. (single stock)", "us_large", "", None, 74.25, "stock", "", ""),
]
PRICE = {s[0]: s[5] for s in SECURITIES}

MODELS = {  # target weights, percent
    "Conservative": {"us_large": 20, "us_small": 5, "intl_dev": 10, "emerging": 0, "bonds": 60, "cash": 5},
    "Balanced": {"us_large": 35, "us_small": 7, "intl_dev": 15, "emerging": 3, "bonds": 37, "cash": 3},
    "Growth": {"us_large": 45, "us_small": 10, "intl_dev": 20, "emerging": 5, "bonds": 18, "cash": 2},
    "Aggressive": {"us_large": 55, "us_small": 12, "intl_dev": 20, "emerging": 8, "bonds": 4, "cash": 1},
}

ADVISORS = {"ADV-01": "Dana Whitfield", "ADV-02": "Marcus Bell"}

# ── Households ────────────────────────────────────────────────────────────────────────────────────────────────
HOUSEHOLDS = [
    dict(household_id="H-101", name="Hartley household", members="Tom Hartley (61), Ruth Hartley (59)",
         advisor="ADV-01", model="Balanced", discretionary=True, fed_ordinary=32, fed_ltcg=15, niit=True,
         state_rate=5.0, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=12_400,
         concentrated_ticker="", restricted="", restriction_note="",
         notes="Equities rallied through 2026. Rebalanced last in January. Prefers to keep taxes low."),
    dict(household_id="H-102", name="Moreno household", members="Luis Moreno (47), Ana Moreno (45)",
         advisor="ADV-02", model="Growth", discretionary=True, fed_ordinary=35, fed_ltcg=15, niit=True,
         state_rate=9.3, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=8_200,
         concentrated_ticker="", restricted="", restriction_note="",
         notes="Dividends reinvest automatically in the joint account. Ana's Roth IRA buys $1,000 of EMKX on the "
               "1st of each month."),
    dict(household_id="H-103", name="Chen household", members="Grace Chen (68)",
         advisor="ADV-01", model="Conservative", discretionary=True, fed_ordinary=24, fed_ltcg=15, niit=False,
         state_rate=4.0, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=3_100,
         concentrated_ticker="", restricted="", restriction_note="",
         notes="Retired. Quarterly review. Rebalanced in September."),
    dict(household_id="H-104", name="Brooks household", members="Jordan Brooks (36)",
         advisor="ADV-02", model="Aggressive", discretionary=True, fed_ordinary=24, fed_ltcg=15, niit=False,
         state_rate=6.0, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=0,
         concentrated_ticker="", restricted="", restriction_note="",
         notes="Deposited a $250,000 bonus on 14 Dec 2026 and asked for it to be invested."),
    dict(household_id="H-105", name="Whitaker household", members="Helen Whitaker (58)",
         advisor="ADV-01", model="Growth", discretionary=False, fed_ordinary=37, fed_ltcg=20, niit=True,
         state_rate=4.5, loss_carryforward=0, gains_budget=150_000, realized_ytd_st=0, realized_ytd_lt=60_000,
         concentrated_ticker="KVRA", restricted="", restriction_note="",
         notes="Former Kovara Systems executive; KVRA shares came from options exercised in 2015 and 2018. The "
               "IPS caps realized gains at $150,000 a year while KVRA is sold down below 10%. Non-discretionary: "
               "the client must agree to each trade."),
    dict(household_id="H-106", name="Okafor household", members="Samuel Okafor (74)",
         advisor="ADV-02", model="Balanced", discretionary=True, fed_ordinary=22, fed_ltcg=15, niit=False,
         state_rate=3.0, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=0,
         concentrated_ticker="", restricted="", restriction_note="",
         notes="Takes required minimum distributions from the IRA. $48,000 of the 2026 RMD is still to be paid, "
               "scheduled for 22 Dec 2026."),
    dict(household_id="H-107", name="Lindqvist household", members="Erik Lindqvist (55)",
         advisor="ADV-01", model="Growth", discretionary=True, fed_ordinary=35, fed_ltcg=15, niit=True,
         state_rate=5.5, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=-6_400,
         concentrated_ticker="", restricted="BLTN",
         restriction_note="Client is a director of Beltane Therapeutics: BLTN trades need pre-clearance and the "
                          "company's trading window is closed until 29 Jan 2027.",
         notes="Sold IDVX at a loss on 2 Dec 2026 to harvest it."),
    dict(household_id="H-108", name="Reyes household", members="Maya Reyes (41)",
         advisor="ADV-02", model="Aggressive", discretionary=True, fed_ordinary=35, fed_ltcg=15, niit=True,
         state_rate=0.0, loss_carryforward=0, gains_budget="", realized_ytd_st=0, realized_ytd_lt=0,
         concentrated_ticker="", restricted="", restriction_note="",
         notes="Moved her account to us in January 2026 and was invested on 5 Jan 2026. Lives in a state with no "
               "income tax."),
]

D = date.fromisoformat
# Holdings: account -> (cash, [(ticker, market value, [(fraction, cost / price, acquired)])])
ACCOUNTS = [
    ("H101-TAX", "H-101", "Joint brokerage", "taxable", "Tom & Ruth Hartley", 32_000, [
        ("ULCX", 640_000, [(0.6, 0.48, "2019-03-11"), (0.4, 0.71, "2022-06-20")]),
        ("USCX", 128_000, [(1.0, 0.74, "2021-02-08")]),
        ("IDVX", 224_000, [(1.0, 0.86, "2021-02-08")]),
        ("EMKX", 48_000, [(1.0, 0.97, "2021-02-08")]),
        ("MUNX", 528_000, [(1.0, 1.01, "2023-01-17")])]),
    ("H101-IRA", "H-101", "Tom's IRA", "ira", "Tom Hartley", 18_000, [
        ("ULCX", 460_000, [(1.0, 0.55, "2020-04-02")]),
        ("USCX", 72_000, [(1.0, 0.8, "2020-04-02")]),
        ("IDVX", 126_000, [(1.0, 0.9, "2020-04-02")]),
        ("EMKX", 27_000, [(1.0, 1.0, "2020-04-02")]),
        ("AGGX", 197_000, [(1.0, 1.04, "2020-04-02")])]),
    ("H102-TAX", "H-102", "Joint brokerage", "taxable", "Luis & Ana Moreno", 25_000, [
        ("ULCX", 600_000, [(0.55, 0.52, "2020-09-14"), (0.3, 0.80, "2023-05-02"), (0.15, 0.93, "2026-04-20")]),
        ("USCX", 110_000, [(1.0, 0.83, "2022-10-03")]),
        ("IDVX", 190_000, [(0.6, 0.95, "2021-06-01"), (0.4, 1.12, "2026-02-17")]),
        ("EMKX", 42_000, [(0.95, 1.18, "2026-03-09"), (0.05, 1.01, "2026-12-07")]),
        ("MUNX", 133_000, [(1.0, 1.02, "2023-05-02")])]),
    ("H102-ROTH", "H-102", "Ana's Roth IRA", "roth", "Ana Moreno", 3_000, [
        ("ULCX", 75_000, [(1.0, 0.7, "2021-01-05")]),
        ("USCX", 15_000, [(1.0, 0.85, "2021-01-05")]),
        ("IDVX", 22_000, [(1.0, 0.97, "2021-01-05")]),
        ("EMKX", 8_000, [(0.75, 1.05, "2025-06-02"), (0.125, 1.03, "2026-11-02"), (0.125, 1.01, "2026-12-01")]),
        ("AGGX", 27_000, [(1.0, 1.03, "2021-01-05")])]),
    ("H103-TAX", "H-103", "Individual brokerage", "taxable", "Grace Chen", 22_000, [
        ("ULCX", 101_000, [(1.0, 0.62, "2018-08-20")]),
        ("USCX", 24_000, [(1.0, 0.78, "2018-08-20")]),
        ("IDVX", 49_000, [(1.0, 0.91, "2018-08-20")]),
        ("AGGX", 104_000, [(1.0, 1.03, "2022-03-14")])]),
    ("H103-IRA", "H-103", "Rollover IRA", "ira", "Grace Chen", 18_000, [
        ("ULCX", 72_000, [(1.0, 0.66, "2019-01-07")]),
        ("USCX", 21_000, [(1.0, 0.9, "2019-01-07")]),
        ("IDVX", 42_000, [(1.0, 0.95, "2019-01-07")]),
        ("AGGX", 347_000, [(1.0, 1.05, "2019-01-07")])]),
    ("H104-TAX", "H-104", "Individual brokerage", "taxable", "Jordan Brooks", 264_000, [
        ("ULCX", 790_000, [(0.7, 0.62, "2021-07-12"), (0.3, 0.9, "2024-03-04")]),
        ("USCX", 170_000, [(1.0, 0.88, "2022-01-10")]),
        ("IDVX", 280_000, [(1.0, 0.92, "2022-01-10")]),
        ("EMKX", 105_000, [(1.0, 0.99, "2022-01-10")]),
        ("AGGX", 52_000, [(1.0, 1.02, "2022-01-10")])]),
    ("H105-TAX", "H-105", "Individual brokerage", "taxable", "Helen Whitaker", 40_000, [
        ("KVRA", 900_000, [(0.62, 22.0 / 186.5, "2015-08-03"), (0.38, 41.0 / 186.5, "2018-11-15")]),
        ("ULCX", 450_000, [(1.0, 0.67, "2020-02-03")]),
        ("USCX", 190_000, [(1.0, 0.8, "2020-02-03")]),
        ("IDVX", 260_000, [(1.0, 0.9, "2020-02-03")]),
        ("EMKX", 100_000, [(1.0, 1.0, "2020-02-03")]),
        ("MUNX", 260_000, [(1.0, 1.02, "2020-02-03")])]),
    ("H105-IRA", "H-105", "IRA", "ira", "Helen Whitaker", 10_000, [
        ("ULCX", 150_000, [(1.0, 0.6, "2017-05-01")]),
        ("USCX", 70_000, [(1.0, 0.8, "2017-05-01")]),
        ("IDVX", 140_000, [(1.0, 0.9, "2017-05-01")]),
        ("EMKX", 30_000, [(1.0, 1.0, "2017-05-01")]),
        ("AGGX", 200_000, [(1.0, 1.04, "2017-05-01")])]),
    ("H106-IRA", "H-106", "IRA", "ira", "Samuel Okafor", 6_000, [
        ("ULCX", 400_000, [(1.0, 0.6, "2016-03-01")]),
        ("USCX", 75_000, [(1.0, 0.8, "2016-03-01")]),
        ("IDVX", 150_000, [(1.0, 0.9, "2016-03-01")]),
        ("EMKX", 30_000, [(1.0, 1.0, "2016-03-01")]),
        ("AGGX", 339_000, [(1.0, 1.04, "2016-03-01")])]),
    ("H106-TAX", "H-106", "Individual brokerage", "taxable", "Samuel Okafor", 20_000, [
        ("ULCX", 140_000, [(1.0, 0.58, "2017-09-05")]),
        ("USCX", 25_000, [(1.0, 0.8, "2017-09-05")]),
        ("IDVX", 60_000, [(1.0, 0.9, "2017-09-05")]),
        ("EMKX", 12_000, [(1.0, 1.0, "2017-09-05")]),
        ("AGGX", 143_000, [(1.0, 1.03, "2017-09-05")])]),
    ("H107-TAX", "H-107", "Individual brokerage", "taxable", "Erik Lindqvist", 26_000, [
        ("ULCX", 600_000, [(0.5, 0.58, "2019-10-07"), (0.5, 0.76, "2022-09-26")]),
        ("BLTN", 120_000, [(1.0, 0.35, "2020-06-15")]),
        ("USCX", 130_000, [(1.0, 0.82, "2021-03-01")]),
        ("IDVA", 210_000, [(1.0, 1.0, "2026-12-02")]),
        ("EMKX", 60_000, [(1.0, 0.97, "2021-03-01")]),
        ("MUNX", 154_000, [(1.0, 1.01, "2021-03-01")])]),
    ("H108-TAX", "H-108", "Individual brokerage", "taxable", "Maya Reyes", 8_000, [
        ("ULCX", 408_000, [(1.0, 0.78, "2026-01-05")]),
        ("USCX", 140_000, [(1.0, 0.74, "2026-01-05")]),
        ("IDVX", 150_000, [(1.0, 0.86, "2026-01-05")]),
        ("EMKX", 62_000, [(1.0, 0.95, "2026-01-05")]),
        ("AGGX", 32_000, [(1.0, 1.0, "2026-01-05")])]),
]

# Transactions other than the purchases implied by recent lots
EXTRA_TRANSACTIONS = [
    ("2026-12-14", "H104-TAX", "", "deposit", "", "", 250_000, "", "Year-end bonus, wired in"),
    ("2026-12-02", "H107-TAX", "IDVX", "sell", 3_690, 56.90, 209_961, -6_400, "Tax-loss harvest; proceeds bought IDVA"),
    ("2026-11-20", "H106-IRA", "", "withdrawal", "", "", 30_000, "", "Part of the 2026 RMD"),
    ("2026-12-07", "H102-TAX", "EMKX", "dividend", "", "", 2_100, "", "EMKX dividend, reinvested"),
]
SCHEDULED = [
    # date, account, ticker, action, amount, recurring, note
    ("2027-01-01", "H102-ROTH", "EMKX", "auto_invest", 1_000, "monthly", "Automatic monthly purchase"),
    ("2026-12-22", "H106-IRA", "", "withdrawal", 48_000, "", "Rest of the 2026 required minimum distribution"),
]


def build():
    secs = [dict(ticker=t, name=n, asset_class=c, index_tracked=i, expense_ratio_pct="" if e is None else e,
                 price=p, kind=k, role=r, replacement=rep) for t, n, c, i, e, p, k, r, rep in SECURITIES]
    models = [dict(model=m, asset_class=c, target_pct=w) for m, ws in MODELS.items() for c, w in ws.items()]
    households = [{**h, "advisor_id": h["advisor"], "advisor": ADVISORS[h["advisor"]]} for h in HOUSEHOLDS]
    accounts, lots, txns = [], [], []
    for acct, hh, name, typ, owner, cash, holdings in ACCOUNTS:
        accounts.append(dict(account_id=acct, household_id=hh, name=name, type=typ, owner=owner, cash=cash))
        n = 0
        for ticker, value, spec in holdings:
            price = PRICE[ticker]
            for frac, ratio, acquired in spec:
                n += 1
                shares = int(round(value * frac / price))
                cost = round(price * ratio, 2)
                lot_id = f"{acct}-{n:02d}"
                lots.append(dict(lot_id=lot_id, account_id=acct, ticker=ticker, shares=shares,
                                 cost_per_share=cost, acquired=acquired))
                if D(acquired) >= config.AS_OF - timedelta(days=60):
                    how = {"H102-TAX": "dividend_reinvest", "H102-ROTH": "auto_invest"}.get(acct, "buy")
                    txns.append(dict(date=acquired, account_id=acct, ticker=ticker, action=how, shares=shares,
                                     price=cost, amount=round(shares * cost, 2), realized_gain="",
                                     note=f"Created lot {lot_id}"))
    for d, acct, t, action, sh, px, amt, gain, note in EXTRA_TRANSACTIONS:
        txns.append(dict(date=d, account_id=acct, ticker=t, action=action, shares=sh, price=px, amount=amt,
                         realized_gain=gain, note=note))
    txns.sort(key=lambda r: (r["date"], r["account_id"]))
    sched = [dict(date=d, account_id=a, ticker=t, action=x, amount=amt, recurring=r, note=n)
             for d, a, t, x, amt, r, n in SCHEDULED]
    return {"securities": secs, "models": models, "households": households, "accounts": accounts, "lots": lots,
            "transactions": txns, "scheduled": sched}


def write(out_dir=None):
    out_dir = out_dir or config.SEED_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = build()
    for name, rows in tables.items():
        with open(out_dir / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    return {k: len(v) for k, v in tables.items()}


if __name__ == "__main__":
    print(write())
