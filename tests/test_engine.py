"""The eight households each show one part of tax-aware rebalancing."""
import pytest

from rebal.engine import evaluate, propose
from rebal.portfolio import band_pp, is_long_term, long_term_date
from datetime import date


def _trades(plan, account=None, action=None):
    return [t for t in plan["trades"] if (account is None or t["account_id"] == account)
            and (action is None or t["action"] == action)]


def test_bands_and_holding_period():
    assert band_pp(35) == 5 and band_pp(8) == 2 and band_pp(3) == 1
    assert long_term_date(date(2026, 1, 5)) == date(2027, 1, 6)
    assert not is_long_term(date(2026, 1, 5), date(2027, 1, 5)) and is_long_term(date(2026, 1, 5), date(2027, 1, 6))


def test_h101_rebalances_inside_the_ira_at_no_tax():
    p = propose("H-101")
    assert p["breaches_before"] == ["us_large", "bonds"] and p["breaches_after"] == []
    assert p["trades"] and all(t["account_id"] == "H101-IRA" for t in p["trades"])
    assert p["tax"]["estimated_tax"] == 0 and not p["approvals"]["supervising_principal"]


def test_h102_harvests_losses_without_buying_back_the_same_index():
    p = propose("H-102")
    sold = {t["ticker"] for t in _trades(p, "H102-TAX", "sell")}
    bought = {t["ticker"] for t in _trades(p, action="buy")}
    assert {"EMKX", "IDVX"} <= sold
    assert not ({"EMKX", "IDVX"} & bought) and {"EMKB", "IDVA"} <= bought
    # the reinvested dividend lot is sold in the same swap, so only the Roth purchases wash part of the loss
    emkx = next(t for t in _trades(p, "H102-TAX", "sell") if t["ticker"] == "EMKX")
    assert "H102-TAX-08" in {l["lot_id"] for l in emkx["lots"]}
    perm = [w for w in p["wash_sales"] if w["permanent"]]
    assert len(perm) == 2 and any(w["replacement"].get("scheduled") for w in perm)
    assert 0 < p["tax"]["wash_sale_disallowed"] < 1_000
    assert p["tax"]["losses_harvested"] > 15_000 and p["tax"]["estimated_tax"] < 0


def test_h103_inside_bands_means_no_trades():
    p = propose("H-103")
    assert p["trades"] == [] and not p["engine"]["triggered"]


def test_h104_invests_the_deposit_without_selling():
    p = propose("H-104")
    assert p["trades"] and not _trades(p, action="sell")
    assert p["tax"]["estimated_tax"] == 0 and p["breaches_after"] == []


def test_h105_respects_gains_budget_and_needs_principal_and_consent():
    p = propose("H-105")
    kvra = next(t for t in _trades(p, "H105-TAX", "sell") if t["ticker"] == "KVRA")
    assert kvra["lots"][0]["lot_id"] == "H105-TAX-02"          # highest-basis lot first
    assert p["gains_budget"]["remaining_after"] >= 0
    assert p["approvals"]["supervising_principal"] and p["approvals"]["client_consent"]


def test_h106_raises_cash_for_the_rmd_in_the_ira():
    p = propose("H-106")
    assert p["cash_after"]["H106-IRA"] >= 48_000
    assert all(t["account_id"] == "H106-IRA" for t in p["trades"])


def test_h107_never_trades_restricted_stock_and_avoids_recent_loss_index():
    p = propose("H-107")
    assert "BLTN" not in {t["ticker"] for t in p["trades"]}
    bought = {t["ticker"] for t in _trades(p, action="buy")}
    assert "IDVX" not in bought and "IDVA" in bought and "MUNX" in bought   # 35% bracket buys munis
    with pytest.raises(ValueError, match="restricted"):
        evaluate("H-107", [{"account_id": "H107-TAX", "ticker": "BLTN", "action": "sell", "shares": 100}])


def test_h108_waits_for_long_term_unless_told_not_to():
    wait = propose("H-108")
    assert wait["trades"] == [] and wait["engine"]["deferred_lots"]
    assert wait["engine"]["deferred_lots"][0]["long_term_on"] == "2027-01-06"
    now = propose("H-108", defer_short_term=False)
    assert now["tax"]["short_term_gains"] > 0 and now["tax"]["estimated_tax"] > 0
    assert now["deferral_opportunities"] and now["breaches_after"] == []


def test_evaluate_catches_bad_trades_and_wash_sales():
    with pytest.raises(ValueError, match="only"):
        evaluate("H-101", [{"account_id": "H101-TAX", "ticker": "EMKX", "action": "sell", "shares": 10**6}])
    with pytest.raises(ValueError, match="overdrawn"):
        evaluate("H-101", [{"account_id": "H101-TAX", "ticker": "ULCX", "action": "buy", "shares": 1000}])
    with pytest.raises(ValueError, match="not an account"):
        evaluate("H-101", [{"account_id": "H102-TAX", "ticker": "ULCX", "action": "buy", "shares": 1}])
    # buying IDVX back 14 days after a loss sale is flagged
    ev = evaluate("H-107", [{"account_id": "H107-TAX", "ticker": "IDVX", "action": "buy", "shares": 100}])
    assert any("washes" in w for w in ev["warnings"])
