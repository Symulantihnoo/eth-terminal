"""Testy zakładki „Prosta” (kiedy sprzedać) – bez sieci."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth import simple as sp  # noqa: E402

FLAT = {"1h": 0, "4h": 0}
DOWN = {"1h": -3, "4h": -3}


def _hold(buy=3000.0, ccy="USD"):
    return sp.make_hold(buy, ccy, 0.5, atr_d_pct=4.0, fee_pct=0.4, bought_at=1_700_000_000)


def test_plan_levels():
    h = _hold()
    assert h["sl_pct"] == 8.0 and abs(h["sl"] - 2760) < 1e-6
    assert h["tp"][0] < h["tp"][1] < h["tp"][2] and h["tp"][0] > 3000 * 1.08
    assert sp.make_hold(3000, "USD", 0, 0.5, 0.4)["sl_pct"] == 4.0  # min 4%
    assert sp.make_hold(3000, "USD", 0, 20, 0.4)["sl_pct"] == 15.0  # max 15%


def test_stages():
    h = _hold()
    ev = lambda p, peak=None, tr=FLAT: sp.evaluate(h, p, peak or p, None, tr)  # noqa: E731
    assert ev(3010)["stage"] == "HOLD"
    assert ev(2700)["stage"] == "SL"
    assert ev(h["tp"][0] + 1)["stage"] == "TP1"
    assert ev(h["tp"][1] + 1)["stage"] == "TP2"
    assert ev(h["tp"][2] + 1)["stage"] == "TP3"
    assert ev(3100, tr=DOWN)["stage"] == "WEAK"
    assert ev(2990, tr=DOWN)["stage"] == "HOLD"  # na minusie – trzymaj stop lossa
    # po 1. celu cena spada -> stop ochronny (nie niżej niż cena zakupu z opłatami)
    r = ev(3020, peak=h["tp"][0] + 5)
    assert r["stage"] == "TRAIL" and r["trail"] >= h["breakeven"]


def test_pln_and_pnl():
    h = sp.make_hold(12000, "PLN", 0.1, 4.0, 0.0)
    r = sp.evaluate(h, 3300, 3300, 4.0, FLAT)  # 3300 $ * 4 = 13200 zł
    assert abs(r["price"] - 13200) < 1e-6 and abs(r["pnl_pct"] - 10) < 1e-6 and abs(r["pnl_amt"] - 120) < 1e-6
    assert sp.evaluate(h, 3300, 3300, None, FLAT)["stage"] == "NOFX"


def test_peak_since():
    idx = pd.date_range("2026-11-17", periods=5, freq="h", tz="UTC")
    h1 = pd.DataFrame({"high": [10, 50, 20, 30, 25]}, index=idx)
    t = idx[2].timestamp()
    assert sp.peak_since(h1, t, 22) == 30
    assert sp.peak_since(None, t, 22) == 22


def test_bot_events_once_each():
    h = _hold()
    state = {}
    ev = lambda p: sp.evaluate(h, p, p, None, FLAT)  # noqa: E731
    assert sp.bot_events(h, ev(3010), state) == ["NEW"]
    assert sp.bot_events(h, ev(3010), state) == []
    assert sp.bot_events(h, ev(h["tp"][1] + 1), state) == ["TP2"]  # przeskok – tylko najwyższy cel
    assert sp.bot_events(h, ev(h["tp"][0] + 1), state) == []  # TP1 uznany za wysłany
    assert sp.bot_events(h, ev(h["tp"][1] + 1), state) == []
    w = sp.evaluate(h, 3100, 3100, None, DOWN)
    assert sp.bot_events(h, w, state, now=1000) == []  # 12 h od weak_at=0 nie minęło? (now=1000 < 12h)
    assert sp.bot_events(h, w, state, now=100_000) == ["WEAK"]
    assert sp.bot_events(h, w, state, now=100_100) == []
    assert sp.bot_events(None, w, state) == [] and "simple" not in state


def test_long_mode_own_targets():
    h = sp.make_hold(7000, "PLN", 1.0, 4.0, 0.4, mode="long", targets=[15000, 10000, 0],
                     fracs=[0.3, 0.7], sl_pct=20, trail_pct=15)
    assert h["tp"] == [10000, 15000] and abs(h["tp_frac"][0] - 0.3) < 1e-9 and abs(h["tp_frac"][1] - 0.7) < 1e-9
    assert h["sl"] == 5600 and h["weak_tfs"] == ["1D"]
    r = lambda pln, peak=None, tr=FLAT: sp.evaluate(h, pln / 4, (peak or pln) / 4, 4.0, tr)  # noqa: E731
    assert r(8000)["stage"] == "HOLD" and r(8000)["near"] is None
    assert r(9800)["near"] == "NEAR_TP1"                  # 2% przed celem (próg 3%)
    assert r(10100)["stage"] == "TP1"
    assert r(15100)["stage"] == "TP2"                     # ostatni cel = reszta
    assert r(12000, peak=14500)["stage"] == "TRAIL"       # −17% od szczytu po 1. celu
    assert r(13000, peak=14500)["stage"] == "TP1"         # −10% – jeszcze trzymaj resztę
    assert r(5700)["near"] == "NEAR_SL" and r(5500)["stage"] == "SL"
    assert r(8000, tr={"1h": -3, "4h": -3, "1D": 0})["stage"] == "HOLD"  # długi plan patrzy na 1D
    assert r(8000, tr={"1D": -3})["stage"] == "WEAK"
    assert "30%" in sp.target_label(h, 0) and sp.target_label(h, 1) == "sprzedaj resztę"
    import pytest
    with pytest.raises(ValueError):
        sp.make_hold(7000, "PLN", 0, 4.0, 0.4, mode="long", targets=[6000])


def test_near_events_once_and_skipped_after_target():
    h = sp.make_hold(7000, "PLN", 0, 4.0, 0.4, mode="long", targets=[10000, 15000], fracs=[0.5])
    state = {}
    r = lambda pln: sp.evaluate(h, pln / 4, pln / 4, 4.0, FLAT)  # noqa: E731
    assert sp.bot_events(h, r(8000), state) == ["NEW"]
    assert sp.bot_events(h, r(9800), state) == ["NEAR_TP1"]
    assert sp.bot_events(h, r(9850), state) == []
    assert sp.bot_events(h, r(10100), state) == ["TP1"]
    assert sp.bot_events(h, r(14700), state) == ["NEAR_TP2"]
    assert sp.bot_events(h, r(15200), state) == ["TP2"]
    for st_ in ("NEAR_TP1", "TP1", "NEAR_TP2", "TP2"):
        assert sp.stage_title(h, st_) and sp.stage_text(h, st_)
