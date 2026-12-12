"""Testy ćwiczeń na niby (paper trading) – bez sieci."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth import paper as pp  # noqa: E402

FLAT = {"1h": 0, "4h": 0}
FEE, SLIP = 0.4, 5.0


def _acc():
    a = pp.new_account(10_000, 3000, now=1000)
    t = pp.open_trade(a, 3000, atr_d_pct=4.0, risk_pct=1.0, fee_pct=FEE, slip_bp=SLIP, now=1000)
    return a, t


def test_open_sizes_by_risk_without_leverage():
    a, t = _acc()
    assert t is not None and a["cash"] > 0
    loss_at_sl = t["cost"] - t["qty"] * t["plan"]["sl"] * (1 - SLIP / 1e4) * (1 - FEE / 100)
    assert abs(loss_at_sl - 100) < 1.0  # 1% z 10 000
    assert pp.open_trade(a, 3000, 4.0, 1.0, FEE, SLIP) is None  # już otwarta
    big = pp.new_account(1000, 3000)
    t2 = pp.open_trade(big, 3000, 0.1, 50.0, FEE, SLIP)  # ogromne ryzyko -> ograniczone gotówką
    assert big["cash"] >= -1e-6 and t2["cost"] <= 1000 + 1e-6


def test_stop_loss_closes_with_loss_and_gap_is_worse():
    a, t = _acc()
    sl = t["plan"]["sl"]
    ev = pp.step(a, sl * 0.97, sl * 0.97, FLAT, FEE, SLIP, now=2000)  # przeskok poniżej SL
    assert ev and ev[0]["closed"] and a["open"] is None
    r = a["closed"][0]
    assert r["reason"] == "stop loss" and r["pnl_usd"] < -100  # gorzej niż planowane 1%
    assert abs(pp.equity(a, 1) - (10_000 + r["pnl_usd"])) < 1e-6


def test_partial_take_profits_then_trailing():
    a, t = _acc()
    tp = t["plan"]["tp"]
    e1 = pp.step(a, tp[0] + 1, tp[0] + 1, FLAT, FEE, SLIP)
    assert e1 and not e1[0]["closed"] and abs(a["open"]["qty_left"] - t["qty"] * 2 / 3) < 1e-9
    assert pp.step(a, tp[0] + 2, tp[0] + 2, FLAT, FEE, SLIP) == []  # bez powtórek
    e2 = pp.step(a, t["plan"]["breakeven"], tp[0] + 2, FLAT, FEE, SLIP)  # spadek do stopu ochronnego
    assert e2[0]["closed"] and a["closed"][0]["reason"] == "stop ochronny"
    assert a["closed"][0]["pnl_usd"] > 0  # zysk z 1. celu zachowany
    s = pp.stats(a, 3000)
    assert s["n"] == 1 and s["wins"] == 1 and s["ret_pct"] > 0


def test_disabled_does_not_open():
    a = pp.new_account(10_000, 3000)
    a["enabled"] = False
    assert pp.open_trade(a, 3000, 4.0, 1.0, FEE, SLIP) is None
