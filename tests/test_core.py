"""Testy jednostkowe logiki. Dane syntetyczne służą WYŁĄCZNIE do testów – nigdy nie trafiają do UI."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth import alerts as al  # noqa: E402
from eth import backtest as bt  # noqa: E402
from eth import data as dt  # noqa: E402
from eth import forecast as fc  # noqa: E402
from eth import forecast_log as flog  # noqa: E402
from eth import indicators as ind  # noqa: E402
from eth import risk as rk  # noqa: E402


def synth(n=1200, seed=1, freq="1h"):
    rng = np.random.default_rng(seed)
    r = rng.normal(0, 0.01, n)
    close = 2000 * np.exp(np.cumsum(r))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.004, n))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.004, n))
    idx = pd.date_range("2025-01-01", periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close,
                         "volume": rng.lognormal(5, 0.5, n)}, index=idx)


# --- dane -------------------------------------------------------------------
def test_validate_detects_bad_candles():
    df = synth(100)
    assert dt.validate_ohlcv(df, 60) == []
    bad = df.copy()
    bad.iloc[5, bad.columns.get_loc("high")] = bad.iloc[5]["low"] * 0.5
    assert any("high/low" in x for x in dt.validate_ohlcv(bad, 60))
    bad2 = df.copy()
    bad2.iloc[3, 0] = np.nan
    assert dt.validate_ohlcv(bad2, 60)


def test_stale_detection():
    df = synth(50)
    assert dt.is_stale(df, 60, now=df.index[-1] + pd.Timedelta(hours=10))
    assert not dt.is_stale(df, 60, now=df.index[-1] + pd.Timedelta(minutes=30))


def test_liquidity_and_slippage():
    bids = np.array([[1999, 10], [1998, 10]])
    asks = np.array([[2001, 10], [2002, 10]])
    s = dt.liquidity_stats(bids, asks)
    assert s["spread_bp"] == pytest.approx(10.0, rel=1e-3)
    assert dt.estimate_slippage_bp(bids, asks, 2001 * 5, "buy") == pytest.approx(5.0, rel=1e-3)
    assert np.isnan(dt.estimate_slippage_bp(bids, asks, 1e9, "buy"))


# --- wskaźniki ----------------------------------------------------------------
def test_indicators_ranges():
    d = ind.add_all(synth(500))
    assert d["rsi"].dropna().between(0, 100).all()
    assert (d["atr"].dropna() > 0).all()
    assert d["adx"].dropna().between(0, 100).all()
    assert (d["bb_up"].dropna() >= d["bb_lo"].dropna()).all()


def test_indicators_no_lookahead():
    df = synth(600)
    full = fc.build_features(df)
    part = fc.build_features(df.iloc[:400])
    pd.testing.assert_frame_equal(full.iloc[:400], part, check_exact=False, rtol=1e-9)


def test_breakouts_use_past_channel():
    df = synth(200)
    ev = ind.breakouts(df)
    for e in ev:
        i = df.index.get_loc(e["czas"])
        prev_hi = df["high"].iloc[i - 20:i].max()
        prev_lo = df["low"].iloc[i - 20:i].min()
        assert e["poziom"] in (pytest.approx(prev_hi), pytest.approx(prev_lo))


# --- prognozy ---------------------------------------------------------------
def test_labels_exclusive():
    c = pd.Series([100, 102, 99, 100, 100.2])
    y = fc.make_labels(c, 1, 1.0)
    assert list(y.iloc[:4]) == [2, 0, 2, 1]
    assert np.isnan(y.iloc[-1])


def test_forecast_probs_sum_to_one_and_intervals():
    r = fc.forecast(synth(1200), "4h", 1.0, n_boot=5)
    assert r.reliable, r.reason
    assert r.probs.sum() == pytest.approx(1.0)
    assert (r.probs >= 0).all()
    assert (r.lo <= r.hi + 1e-12).all()
    assert 0 <= r.weight <= 1
    # model na losowym błądzeniu nie powinien istotnie bić bazowego
    assert r.metrics["skill_vs_bazowy"] < 0.05


def test_forecast_refuses_bad_data():
    r = fc.forecast(synth(1200), "1h", 0.5, data_ok=False, data_reason="test")
    assert not r.reliable and "niewiarygodne" in r.reason
    r2 = fc.forecast(synth(200), "1h", 0.5)
    assert not r2.reliable


def test_walk_forward_purge():
    df = synth(1000)
    X = fc.build_features(df)
    y = fc.make_labels(df["close"], 24, 2.0)
    m = X.notna().all(axis=1) & y.notna()
    oos = fc.walk_forward(X[m], y[m], 24)
    assert len(oos) > 0
    # pierwsza predykcja OOS jest późniejsza niż koniec okna uczącego + purge
    first = X[m].index.get_loc(oos.index[0])
    assert first >= fc.MIN_TRAIN + 24


def test_forecast_ignores_unclosed_candle():
    df = synth(1100)
    df["closed"] = True
    df2 = df.copy()
    df2.loc[df2.index[-1], "closed"] = False
    df2.loc[df2.index[-1], ["close", "high"]] = [99999, 99999]
    r = fc.forecast(df2, "1h", 0.5, n_boot=3)
    assert r.as_of == df.index[-2]


# --- ryzyko / kalkulator ----------------------------------------------------
def test_position_size_risk_matches():
    c = rk.Costs(fee_pct=0.1, spread_bp=2, slippage_bp=3)
    ps = rk.position_size(10000, 1.0, 2000, 1950, c)
    assert ps["maks_strata_USDT"] == pytest.approx(100, rel=1e-6)
    assert not ps["ograniczono_brak_dźwigni"]


def test_position_size_no_leverage_cap():
    c = rk.Costs(0.1, 2, 3)
    ps = rk.position_size(1000, 1.0, 2000, 1999, c)
    assert ps["ograniczono_brak_dźwigni"]
    assert ps["wartość_pozycji_USDT"] <= 1000


def test_risk_scores_bounds_and_wait_on_bad_data():
    ctx = {"trend_scores": {"1h": 3, "4h": 3, "1D": 3}, "atr_pct_pctile": 0.2, "rsi": 55,
           "probs": np.array([0.2, 0.3, 0.5]), "rr_long": 3, "rr_short": 0.5, "spread_bp": 1, "depth_usd": 5e6,
           "data_ok": True}
    r = rk.assess(ctx)
    assert 0 <= r.score_long <= 100 and 0 <= r.score_short <= 100
    assert r.score_long < r.score_short
    assert r.decision == "LONG"
    r2 = rk.assess({**ctx, "data_ok": False})
    assert r2.decision == "WAIT"


def test_trade_scenario_costs():
    c = rk.Costs(0.4, 2, 5)
    sc = rk.trade_scenario("LONG", 2000, 30, {"supports": [], "resistances": []}, c, 1.0, 1990, 1980)
    t = sc["tabela"].set_index("poziom")
    assert sc["stop_loss"] == pytest.approx(1955)
    assert t.loc["SL", "wynik_netto_USDT"] < t.loc["SL", "wynik_brutto_USDT"]
    assert t.loc["TP1", "wynik_netto_USDT"] < t.loc["TP1", "wynik_brutto_USDT"]
    assert sc["tp"] == pytest.approx([2045, 2090, 2135])


# --- backtest ---------------------------------------------------------------
def test_backtest_enters_next_open_and_costs():
    df = synth(300)
    sig = pd.Series(0, index=df.index)
    sig.iloc[10] = 1
    m0, _, tr0 = bt.run_signals(df, sig, 5, rk.Costs(0, 0, 0), "x")
    m1, _, tr1 = bt.run_signals(df, sig, 5, rk.Costs(0.4, 2, 5), "x")
    assert tr0.iloc[0]["wejście_czas"] == df.index[11]
    assert tr0.iloc[0]["wejście"] == df["open"].iloc[11]
    assert tr1.iloc[0]["pnl_pct"] < tr0.iloc[0]["pnl_pct"]


def test_backtest_no_signal_no_trades():
    df = synth(100)
    m, eq, tr = bt.run_signals(df, pd.Series(0, index=df.index), 4, rk.Costs(), "x")
    assert m["liczba_transakcji"] == 0 and eq.iloc[-1] == 1.0


def test_backtest_signal_from_future_not_used():
    """Zmiana cen PO sygnale nie zmienia decyzji o wejściu (sygnał znany w t, wejście w t+1)."""
    df = synth(200)
    sig = pd.Series(0, index=df.index)
    sig.iloc[50] = 1
    _, _, a = bt.run_signals(df, sig, 3, rk.Costs(), "x")
    df2 = df.copy()
    df2.iloc[60:, :4] *= 2
    _, _, b = bt.run_signals(df2, sig, 3, rk.Costs(), "x")
    assert a.iloc[0]["pnl_pct"] == pytest.approx(b.iloc[0]["pnl_pct"])


# --- dziennik prognoz ---------------------------------------------------------
def test_forecast_log_settlement(tmp_path):
    p = tmp_path / "log.csv"
    df = synth(1100)
    r = fc.forecast(df.iloc[:1000], "4h", 1.0, n_boot=3)
    assert flog.log_forecast(r, "1h", 4, p)
    assert not flog.log_forecast(r, "1h", 4, p)  # duplikat
    n = flog.settle({"1h": df.assign(closed=True)}, p)
    assert n == 1
    log = flog.load(p)
    exp = df["close"].iloc[999 + 4] / df["close"].iloc[999] - 1
    assert log.iloc[0]["zwrot_%"] == pytest.approx(exp * 100)
    ev = flog.evaluate(log)
    assert ev["n"] == 1 and 0 <= ev["brier"] <= 2


# --- alerty -------------------------------------------------------------------
def test_alerts_sl_and_dedupe(tmp_path):
    hist = tmp_path / "h.jsonl"
    eng = al.AlertEngine([al.InAppNotifier(hist)], state_path=tmp_path / "s.json")
    snap = {"price": 1900, "now": 1000.0, "positions": [{"id": "A", "kierunek": "LONG", "SL": 1950}],
            "ret_15m_pct": -3.0, "trend_labels": {"1h": "▼"}, "risk_decision": "WAIT"}
    a = eng.evaluate(snap, {"move_pct": 1.5})
    kinds = {x.kind for x in a}
    assert {"SL/TP", "ruch"} <= kinds
    assert eng.evaluate({**snap, "now": 1100.0}, {"move_pct": 1.5}) == []  # cooldown
    b = eng.evaluate({**snap, "now": 5000.0, "trend_labels": {"1h": "▲"}, "risk_decision": "LONG"}, {"move_pct": 9})
    assert {"trend", "ryzyko"} <= {x.kind for x in b}
    assert len(al.load_history(path=hist)) >= 4


def test_telegram_disabled_by_default():
    assert al.TelegramNotifier().enabled is False
