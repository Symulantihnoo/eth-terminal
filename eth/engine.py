"""Wspólny silnik analizy – używany przez aplikację (app.py) i bota (bot.py), żeby zawsze mówiły to samo.

* assistant_eval() – lista warunków kupna, ocena okazji w %, werdykt asystenta.
* risk_level()     – słowna ocena ryzyka.
* Analyzer         – pełny cykl dla bota: pobranie danych -> wskaźniki -> prognozy -> ryzyko -> asystent.
Wszystko to oceny modelu, nie porada inwestycyjna. Brak kluczy, brak zleceń.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from . import data as dt
from . import forecast as fc
from . import indicators as ind
from . import risk as rk

VERDICTS = {
    "BUY": ("🟢 WARUNKI SPRZYJAJĄ KUPNU", "ok",
            "Większość warunków jest spełniona. Jeśli kupujesz – tylko kwotę z kalkulatora i od razu z ustawionym stop loss."),
    "WATCH": ("🟡 OBSERWUJ – JESZCZE NIE TERAZ", "warn",
              "Część warunków jest spełniona, ale brakuje potwierdzenia. Lepiej poczekać na sygnały z listy „Kiedy może być lepiej”."),
    "NO": ("🔴 NIE WCHODŹ TERAZ", "bad",
           "Większość warunków nie jest spełniona. Kupno teraz to płynięcie pod prąd."),
    "NODATA": ("⚪ BRAK OCENY", "warn", "Dane są nieaktualne – asystent nie ocenia sytuacji."),
}


def usd(x: float, dec: int = 0) -> str:
    return f"{x:,.{dec}f} $".replace(",", " ")


def risk_level(atr_pctile: float, score_long: float) -> str:
    if atr_pctile >= 0.7 or score_long >= 55:
        return "WYSOKIE"
    if atr_pctile >= 0.4 or score_long >= 40:
        return "ŚREDNIE"
    return "UMIARKOWANE"


def risk_stats(dD: pd.DataFrame) -> dict:
    rets = dD["close"].pct_change().dropna().tail(90)
    last90 = dD["close"].tail(90)
    return {
        "atr_d": float(dD["atr"].iloc[-1]), "atr_d_pct": float(dD["atr_pct"].iloc[-1]),
        "worst_d": float(rets.min() * 100) if len(rets) else np.nan,
        "best_d": float(rets.max() * 100) if len(rets) else np.nan,
        "dd90": float((last90 / last90.cummax() - 1).min() * 100) if len(last90) else np.nan,
    }


def assistant_eval(price: float, frames: dict, h1_last: pd.Series, levels: dict, trend_scores: dict,
                   forecasts: dict, risk: rk.RiskAssessment, atr_pctile: float, data_ok: bool,
                   pre: Optional[dict] = None) -> dict:
    """frames: {tf: Fetched}. Zwraca warunki, procenty i werdykt asystenta.
    pre: opcjonalnie gotowe ramki ze wskaźnikami {"4h": ..., "1D": ...} (analiza wsteczna – szybciej)."""
    if pre:
        d4, dD = pre["4h"], pre["1D"]
    else:
        h1 = ind.add_all(frames["1h"].df.drop(columns="closed"))
        d4 = ind.add_all(frames["4h"].df.drop(columns="closed")) if "4h" in frames else h1
        dD = ind.add_all(frames["1D"].df.drop(columns="closed"), periods_per_year=365) if "1D" in frames else h1
    ema50_4h = float(d4["ema50"].iloc[-1])
    atr_4h = float(d4["atr"].iloc[-1])
    rs = risk_stats(dD)
    atr_d = rs["atr_d"]
    rsi1 = float(h1_last["rsi"])
    sup0 = levels["supports"][0][0] if levels["supports"] else None
    res0 = levels["resistances"][0][0] if levels["resistances"] else None
    f24, f4 = forecasts.get("24h"), forecasts.get("4h")
    if f24 is not None and f24.reliable:
        probs_ref, src_h = f24.probs, "24h"
    elif f4 is not None and f4.reliable:
        probs_ref, src_h = f4.probs, "4h"
    else:
        probs_ref, src_h = None, None

    conds = []
    conds.append((trend_scores.get("1D", 0) > -2, "Długi trend (wykres dzienny) nie jest spadkowy",
                  "Wykres dzienny musi przestać spadać – cena powinna wrócić nad średnią EMA50 na wykresie dziennym "
                  f"(ok. {usd(float(dD['ema50'].iloc[-1]))})."))
    conds.append((price > ema50_4h, f"Cena jest powyżej średniej z ostatnich dni (EMA50 4h ≈ {usd(ema50_4h)})",
                  f"Cena musi wzrosnąć powyżej {usd(ema50_4h)} – to {(ema50_4h / price - 1) * 100:+.1f}% od teraz "
                  f"(ok. {abs(ema50_4h - price) / atr_d:.1f}× typowy dzienny ruch)."))
    conds.append((40 <= rsi1 <= 70, f"Siła ruchu jest zdrowa (RSI {rsi1:.0f} – między 40 a 70)",
                  "RSI poniżej 40 = cena mocno spada (poczekaj na odbicie). Powyżej 70 = cena „przegrzana” "
                  "(poczekaj na ochłodzenie)."))
    if probs_ref is not None:
        conds.append((probs_ref[2] >= probs_ref[0], "Model nie widzi przewagi spadków",
                      f"Model musi przestać wskazywać przewagę spadków (teraz: spadek {probs_ref[0]:.0%} vs wzrost "
                      f"{probs_ref[2]:.0%})."))
    conds.append((atr_pctile < 0.8, "Rynek nie jest ekstremalnie nerwowy",
                  "Zmienność musi się uspokoić – przy dużych skokach łatwo o stratę większą niż planowana."))
    near_support = sup0 is not None and 0 <= price - sup0 <= 1.5 * atr_4h
    closed1h = frames["1h"].df[frames["1h"].df["closed"]]
    broke_res = any((not e["fałszywe"]) and e["kierunek"] == "góra" and e["potwierdzone_wolumenem"]
                    for e in ind.breakouts(closed1h))
    conds.append((near_support or broke_res,
                  "Dobre miejsce wejścia (blisko „podłogi” albo potwierdzone wybicie w górę)",
                  (f"Najlepiej kupować blisko „podłogi” ok. {usd(sup0)} (strefa {usd(sup0)}–{usd(sup0 + 0.5 * atr_4h)}) "
                   f"albo po wybiciu ponad „sufit”{' ok. ' + usd(res0) if res0 else ''} z dużym wolumenem.")
                  if sup0 else "Poczekaj na wyraźny poziom „podłogi” lub wybicie w górę."))

    n_ok = int(sum(bool(c[0]) for c in conds))
    readiness = n_ok / len(conds) * 100
    model_fav = max(0.0, 100 - risk.score_long)
    overall = 0.6 * readiness + 0.4 * model_fav
    if not data_ok:
        code = "NODATA"
    elif overall >= 70 and risk.decision != "SHORT":
        code = "BUY"
    elif overall >= 45:
        code = "WATCH"
    else:
        code = "NO"
    verdict, vkind, vtxt = VERDICTS[code]
    return {
        "conds": conds, "n_ok": n_ok, "readiness": readiness, "model_fav": model_fav, "overall": overall,
        "code": code, "verdict": verdict, "vkind": vkind, "vtxt": vtxt,
        "probs_ref": probs_ref, "src_h": src_h, "d4": d4, "dD": dD, "ema50_4h": ema50_4h,
        "sup0": sup0, "res0": res0, "risk_word": risk_level(atr_pctile, risk.score_long), **rs,
    }


# ---------------------------------------------------------------------------
# Pełny cykl analizy dla bota (bez Streamlit)
# ---------------------------------------------------------------------------
@dataclass
class Snapshot:
    ok: bool
    error: str = ""
    time: float = field(default_factory=time.time)
    price: float = float("nan")
    data_ok: bool = False
    data_warnings: list = field(default_factory=list)
    trend_scores: dict = field(default_factory=dict)
    trend_labels: dict = field(default_factory=dict)
    levels: dict = field(default_factory=dict)
    forecasts: dict = field(default_factory=dict)
    risk: Optional[rk.RiskAssessment] = None
    asst: dict = field(default_factory=dict)
    scenario_long: dict = field(default_factory=dict)
    sizing: dict = field(default_factory=dict)
    ret_15m_pct: Optional[float] = None
    atr_pct: float = float("nan")
    atr_pct_median: float = float("nan")
    chg24: float = float("nan")
    h1: Optional[pd.DataFrame] = None  # świece 1h (do szczytu ceny od zakupu – zakładka „Prosta”)


class Analyzer:
    """Trzyma pamięć podręczną historii i prognoz (przeliczane co 30 min), żeby szanować limity API."""

    def __init__(self, hist_ttl: int = 1800):
        self.hist_ttl = hist_ttl
        self._hist: dict = {}
        self._fc: dict = {}

    def _history(self, tf: str, n: int) -> dt.Fetched:
        c = self._hist.get(tf)
        if c and time.time() - c[0] < self.hist_ttl:
            return c[1]
        f = dt.get_ohlcv("ETH/USD", tf, history=n)
        self._hist[tf] = (time.time(), f)
        return f

    def _forecast(self, hz: str, thr: float) -> fc.ForecastResult:
        tf, h, _ = fc.HORIZONS[hz]
        try:
            hf = self._history(tf, 3000 if tf == "1h" else 1500)
        except Exception as exc:  # noqa: BLE001
            return fc.ForecastResult(hz, thr, False, reason=f"Brak historii: {exc}")
        key = (hz, thr, str(hf.df.index[-1]))
        if key in self._fc:
            return self._fc[key]
        ok = not hf.stale and not hf.warnings
        r = fc.forecast(hf.df, hz, thr, data_ok=ok, data_reason="; ".join(hf.warnings), n_boot=10)
        self._fc = {k: v for k, v in self._fc.items() if k[0] != hz}
        self._fc[key] = r
        return r

    def run(self, settings: dict) -> Snapshot:
        try:
            tk = dt.get_tickers()
            raw = tk.raw if hasattr(tk, "raw") else {}
            frames = {tf: dt.get_ohlcv("ETH/USD", tf) for tf in ("5m", "1h", "4h", "1D")}
            book, _, _ = dt.get_orderbook()
        except Exception as exc:  # noqa: BLE001
            return Snapshot(ok=False, error=str(exc))

        h1 = ind.add_all(frames["1h"].df.drop(columns="closed"))
        last = h1.iloc[-1]
        price = float(raw.get("ETH/USD", {}).get("last") or last["close"])
        warns = [f"{tf}: {', '.join(f.warnings)}" for tf, f in frames.items() if f.warnings] + list(tk.warnings)
        age_ok = time.time() - tk.fetched_at < 180
        data_ok = bool((not frames["1h"].stale) and (not tk.stale) and age_ok and np.isfinite(book["spread_bp"]))

        trend_scores, trend_labels = {}, {}
        for tf, f in frames.items():
            d = ind.add_all(f.df.drop(columns="closed"))
            if len(d) >= 30:
                trend_labels[tf], trend_scores[tf] = ind.trend_label(d.iloc[-1])
        levels = ind.support_resistance(frames["4h"].df)
        atr_now = float(last["atr"])
        aps = h1["atr_pct"].dropna().tail(500)
        atr_pctile = float((aps < aps.iloc[-1]).mean()) if len(aps) else 0.5

        thr = {"1h": settings["thr_1h"], "4h": settings["thr_4h"], "24h": settings["thr_24h"], "7d": settings["thr_7d"]}
        forecasts = {hz: self._forecast(hz, thr[hz]) for hz in ("4h", "24h")}
        costs = rk.Costs(fee_pct=settings["fee_pct"], spread_bp=float(book["spread_bp"]), slippage_bp=settings["slip_bp"])
        sc_long = rk.trade_scenario("LONG", price, atr_now, levels, costs, 1.0, last["ema20"], last["ema50"])
        sc_short = rk.trade_scenario("SHORT", price, atr_now, levels, costs, 1.0, last["ema20"], last["ema50"])
        f24 = forecasts["24h"]
        risk = rk.assess({
            "trend_scores": {k: trend_scores.get(k) for k in ("1h", "4h", "1D")},
            "trend_labels": {k: trend_labels[k] for k in ("1h", "4h", "1D") if k in trend_labels},
            "atr_pct_pctile": atr_pctile, "rsi": float(last["rsi"]), "macd_hist": float(last["hist"]),
            "probs": f24.probs if f24.reliable else None,
            "rr_long": sc_long["rr_do_poziomu"], "rr_short": sc_short["rr_do_poziomu"],
            "spread_bp": float(book["spread_bp"]), "depth_usd": book["bid_depth_usd_1.0"] + book["ask_depth_usd_1.0"],
            "data_ok": data_ok,
        })
        asst = assistant_eval(price, frames, last, levels, trend_scores, forecasts, risk, atr_pctile, data_ok)
        sizing = rk.position_size(settings.get("capital_usd", settings["capital"]), settings["risk_pct"], price,
                                  sc_long["stop_loss"], costs)
        scq = rk.trade_scenario("LONG", price, atr_now, levels, costs, sizing.get("ilość_ETH", 0.0),
                                last["ema20"], last["ema50"])
        f5 = frames["5m"].df
        ret15 = (price / f5["close"].iloc[-4] - 1) * 100 if len(f5) > 4 else None
        chg24 = (price / h1["close"].iloc[-25] - 1) * 100 if len(h1) > 25 else np.nan
        return Snapshot(ok=True, price=price, data_ok=data_ok, data_warnings=warns, trend_scores=trend_scores,
                        trend_labels=trend_labels, levels=levels, forecasts=forecasts, risk=risk, asst=asst,
                        scenario_long=scq, sizing=sizing, ret_15m_pct=ret15, atr_pct=float(last["atr_pct"]),
                        atr_pct_median=float(aps.median()) if len(aps) else np.nan, chg24=chg24,
                        h1=frames["1h"].df)
