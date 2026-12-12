"""Backtest po kosztach – SYMULACJA historyczna, nie realne wyniki.

Ochrona przed look-ahead:
* Sygnał w świecy t korzysta wyłącznie z predykcji out-of-sample dla t (model uczony do t-h, z purge).
* Wejście po cenie OTWARCIA świecy t+1, wyjście po zamknięciu świecy t+h (lub po SL wewnątrz świecy).
* Waga kalibracji wybrana na 1. połowie predykcji OOS – backtest modelu liczony tylko na 2. połowie.
* Pozycje nie nakładają się; 100% kapitału bez dźwigni.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .risk import Costs


def _metrics(trades: pd.DataFrame, equity: pd.Series, label: str) -> dict:
    if trades.empty:
        return {"strategia": label, "liczba_transakcji": 0, "zwrot_%": 0.0, "max_drawdown_%": 0.0,
                "profit_factor": np.nan, "trafność_%": np.nan, "średnia_transakcja_%": np.nan}
    wins = trades.loc[trades["pnl_pct"] > 0, "pnl_pct"].sum()
    losses = -trades.loc[trades["pnl_pct"] < 0, "pnl_pct"].sum()
    dd = (equity / equity.cummax() - 1).min() * 100
    return {
        "strategia": label,
        "liczba_transakcji": int(len(trades)),
        "zwrot_%": (equity.iloc[-1] / equity.iloc[0] - 1) * 100,
        "max_drawdown_%": float(dd),
        "profit_factor": float(wins / losses) if losses > 0 else np.inf,
        "trafność_%": float((trades["pnl_pct"] > 0).mean() * 100),
        "średnia_transakcja_%": float(trades["pnl_pct"].mean()),
    }


def run_signals(df: pd.DataFrame, signal: pd.Series, h: int, costs: Costs, label: str,
                atr_stop: float | None = None) -> tuple[dict, pd.Series, pd.DataFrame]:
    """signal: +1 long / -1 short / 0 brak, indeksowany czasem świecy, w której sygnał jest ZNANY (po zamknięciu)."""
    d = df[["open", "high", "low", "close"]].copy()
    sig = signal.reindex(d.index).fillna(0).values
    atr_v = None
    if atr_stop:
        from .indicators import atr as _atr
        atr_v = _atr(df).values
    o, hi, lo, c = d["open"].values, d["high"].values, d["low"].values, d["close"].values
    n = len(d)
    eq = np.ones(n)
    cur = 1.0
    trades = []
    i = 0
    while i < n - 1:
        eq[i] = cur
        s = sig[i]
        if s == 0 or i + 1 >= n:
            i += 1
            continue
        entry_i = i + 1
        exit_i = min(i + h, n - 1)
        entry = o[entry_i]
        exit_px = c[exit_i]
        stop = None
        if atr_v is not None and np.isfinite(atr_v[i]):
            stop = entry - s * atr_stop * atr_v[i]
        for j in range(entry_i, exit_i + 1):
            if stop is not None and ((s > 0 and lo[j] <= stop) or (s < 0 and hi[j] >= stop)):
                # luka przez stop: realizacja po gorszej z cen (otwarcie vs stop)
                exit_px = min(stop, o[j]) if s > 0 else max(stop, o[j])
                exit_i = j
                break
        gross = s * (exit_px / entry - 1)
        net = (1 + gross) * (1 - costs.per_side) / (1 + costs.per_side) - 1
        cur *= 1 + net
        trades.append({"wejście_czas": d.index[entry_i], "wyjście_czas": d.index[exit_i], "kierunek": int(s),
                       "wejście": entry, "wyjście": exit_px, "pnl_pct": net * 100})
        for j in range(i, exit_i + 1):
            eq[j] = cur
        i = exit_i + 1
    eq[i:] = cur
    equity = pd.Series(eq, index=d.index)
    tdf = pd.DataFrame(trades)
    return _metrics(tdf, equity, label), equity, tdf


def buy_and_hold(df: pd.DataFrame, costs: Costs) -> tuple[dict, pd.Series]:
    c = df["close"]
    entry = df["open"].iloc[0]
    eq = (c / entry) * (1 - costs.per_side)
    eq = pd.concat([pd.Series([1.0], index=[df.index[0] - pd.Timedelta(seconds=1)]), eq])
    final = eq.iloc[-1] * (1 - costs.per_side)
    eq.iloc[-1] = final
    tr = pd.DataFrame([{"pnl_pct": (final - 1) * 100}])
    return _metrics(tr, eq, "Kup i trzymaj"), eq


def model_signals(oos: pd.DataFrame, edge: float = 0.10, allow_short: bool = False) -> pd.Series:
    """Sygnał z predykcji OOS: long gdy P(wzrost)-P(spadek) > edge (short analogicznie, jeśli dozwolony)."""
    diff = oos["c2"] - oos["c0"]
    s = pd.Series(0, index=oos.index)
    s[diff > edge] = 1
    if allow_short:
        s[diff < -edge] = -1
    return s


def ema_trend_signals(df: pd.DataFrame, fast=20, slow=50) -> pd.Series:
    from .indicators import ema
    e1, e2 = ema(df["close"], fast), ema(df["close"], slow)
    return (e1 > e2).astype(int)


def run_all(df: pd.DataFrame, oos: pd.DataFrame, h: int, costs: Costs, edge: float = 0.10,
            allow_short: bool = False) -> dict:
    """Porównanie: model (2. połowa OOS) vs trend EMA vs kup-i-trzymaj na TYM SAMYM okresie."""
    if "closed" in df.columns:
        df = df[df["closed"]]
    half = len(oos) // 2
    oos2 = oos.iloc[half:]
    period = df.loc[oos2.index[0]:oos2.index[-1]]
    if len(period) < 50:
        return {"błąd": "Za krótki okres out-of-sample do backtestu"}
    m_model, eq_model, tr_model = run_signals(period, model_signals(oos2, edge, allow_short), h, costs,
                                              f"Model (h={h}, próg przewagi {edge:.0%})", atr_stop=2.0)
    # EMA liczone na pełnej historii (tylko przeszłe dane), oceniane na tym samym okresie
    ema_sig = ema_trend_signals(df).loc[period.index]
    m_ema, eq_ema, tr_ema = run_signals(period, ema_sig, h, costs, "Trend EMA20/50 (reguła stała)", atr_stop=2.0)
    m_bh, eq_bh = buy_and_hold(period, costs)
    return {
        "okres": (period.index[0], period.index[-1]),
        "tabela": pd.DataFrame([m_model, m_ema, m_bh]),
        "equity": {"Model": eq_model, "Trend EMA": eq_ema, "Kup i trzymaj": eq_bh},
        "transakcje_model": tr_model,
    }
