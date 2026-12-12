"""Ocena ryzyka LONG / SHORT / WAIT, scenariusze transakcji i kalkulator pozycji.

RISK SCORE (0–100) – udokumentowana metoda
------------------------------------------
To *ocena modelu* (heurystyczna, ważona suma czynników), NIE prawdopodobieństwo straty.
Dla każdego kierunku liczymy 7 składników w skali 0..1 (1 = najbardziej niekorzystnie):

  waga  składnik
  25%   trend przeciwny: średni wynik trendu (EMA) na 1h/4h/1D przeciw kierunkowi
  20%   zmienność: percentyl ATR% (1h) w ostatnich 500 świecach
  15%   prognoza przeciwna: P(ruch przeciwny) – P(ruch zgodny) z modelu 24h (0,6 gdy brak prognozy)
  10%   wykupienie/wyprzedanie: RSI(1h) wysoki dla LONG / niski dla SHORT
  10%   słaby stosunek zysku do ryzyka: R/R do najbliższego oporu/wsparcia < 2,5
  10%   płynność: spread w punktach bazowych i głębokość książki
  10%   jakość danych: nieaktualne dane lub ostrzeżenia walidacji

Score = 100 * suma(waga * składnik). Decyzja:
  LONG  jeśli score_long  <= 45 i score_long  + 10 <= score_short
  SHORT jeśli score_short <= 45 i score_short + 10 <= score_long
  w przeciwnym razie WAIT. Gdy dane są niewiarygodne – zawsze WAIT.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

WEIGHTS = {"trend": 0.25, "zmiennosc": 0.20, "prognoza": 0.15, "rsi": 0.10, "rr": 0.10,
           "plynnosc": 0.10, "dane": 0.10}


@dataclass
class Costs:
    fee_pct: float = 0.40       # prowizja taker na stronę (%), np. Kraken spot ~0,25–0,40%
    spread_bp: float = 2.0      # pełny spread (bp) – połowa płacona przy każdej stronie
    slippage_bp: float = 5.0    # poślizg na stronę (bp)

    @property
    def per_side(self) -> float:
        """Łączny koszt jednej strony transakcji jako ułamek wartości."""
        return self.fee_pct / 100 + self.spread_bp / 2 / 1e4 + self.slippage_bp / 1e4


@dataclass
class RiskAssessment:
    score_long: float
    score_short: float
    decision: str
    components_long: dict
    components_short: dict
    pros: dict = field(default_factory=dict)
    cons: dict = field(default_factory=dict)


def _clip(x):
    return float(np.clip(x, 0.0, 1.0))


def assess(ctx: dict) -> RiskAssessment:
    """ctx: trend_scores {tf: -3..3}, atr_pct_pctile 0..1, rsi, probs [dn, flat, up] lub None,
    rr_long, rr_short, spread_bp, depth_usd, data_ok."""
    ts = [v for v in ctx.get("trend_scores", {}).values() if v is not None]
    avg_t = np.mean(ts) if ts else 0.0
    vol = _clip(ctx.get("atr_pct_pctile", 0.5))
    rsi = ctx.get("rsi", 50.0)
    probs = ctx.get("probs")
    spread = ctx.get("spread_bp", 5.0)
    depth = ctx.get("depth_usd", 1e6)
    liq = _clip(spread / 20) * 0.6 + _clip(1 - depth / 2e6) * 0.4
    data = 0.0 if ctx.get("data_ok", True) else 1.0

    def comp(direction: str) -> dict:
        sgn = 1 if direction == "LONG" else -1
        if probs is None:
            fc = 0.6
        else:
            p_dir = probs[2] if sgn > 0 else probs[0]
            p_opp = probs[0] if sgn > 0 else probs[2]
            fc = _clip(0.5 + (p_opp - p_dir))
        rr = ctx.get("rr_long" if sgn > 0 else "rr_short", 1.0)
        return {
            "trend": _clip((3 - sgn * avg_t) / 6),
            "zmiennosc": vol,
            "prognoza": fc,
            "rsi": _clip((rsi - 50) / 30) if sgn > 0 else _clip((50 - rsi) / 30),
            "rr": _clip((2.5 - (rr if np.isfinite(rr) else 0)) / 2),
            "plynnosc": liq,
            "dane": data,
        }

    cl, cs = comp("LONG"), comp("SHORT")
    sl = 100 * sum(WEIGHTS[k] * v for k, v in cl.items())
    ss = 100 * sum(WEIGHTS[k] * v for k, v in cs.items())
    if not ctx.get("data_ok", True):
        decision = "WAIT"
    elif sl <= 45 and sl + 10 <= ss:
        decision = "LONG"
    elif ss <= 45 and ss + 10 <= sl:
        decision = "SHORT"
    else:
        decision = "WAIT"
    ra = RiskAssessment(sl, ss, decision, cl, cs)
    ra.pros, ra.cons = _arguments(ctx, avg_t)
    return ra


def _arguments(ctx: dict, avg_t: float) -> tuple[dict, dict]:
    """Argumenty ZA i PRZECIW dla LONG i SHORT."""
    pros = {"LONG": [], "SHORT": []}
    cons = {"LONG": [], "SHORT": []}
    tl = ctx.get("trend_labels", {})
    trend_txt = ", ".join(f"{k}: {v}" for k, v in tl.items())
    if avg_t > 0.5:
        pros["LONG"].append(f"Przeważa trend wzrostowy ({trend_txt})")
        cons["SHORT"].append("Pozycja pod prąd dominującego trendu")
    elif avg_t < -0.5:
        pros["SHORT"].append(f"Przeważa trend spadkowy ({trend_txt})")
        cons["LONG"].append("Pozycja pod prąd dominującego trendu")
    else:
        cons["LONG"].append("Brak wyraźnego trendu na wielu interwałach")
        cons["SHORT"].append("Brak wyraźnego trendu na wielu interwałach")
    rsi = ctx.get("rsi", 50)
    if rsi > 70:
        cons["LONG"].append(f"RSI {rsi:.0f} – rynek wykupiony")
        pros["SHORT"].append(f"RSI {rsi:.0f} – możliwa korekta")
    elif rsi < 30:
        cons["SHORT"].append(f"RSI {rsi:.0f} – rynek wyprzedany")
        pros["LONG"].append(f"RSI {rsi:.0f} – możliwe odbicie")
    macd_h = ctx.get("macd_hist")
    if macd_h is not None and np.isfinite(macd_h):
        (pros["LONG"] if macd_h > 0 else pros["SHORT"]).append(
            f"Histogram MACD {'dodatni' if macd_h > 0 else 'ujemny'} (momentum)")
    probs = ctx.get("probs")
    if probs is not None:
        if probs[2] > probs[0] + 0.05:
            pros["LONG"].append(f"Model 24h: P(wzrost) {probs[2]:.0%} > P(spadek) {probs[0]:.0%}")
            cons["SHORT"].append("Prognoza modelu wskazuje przewagę wzrostu")
        elif probs[0] > probs[2] + 0.05:
            pros["SHORT"].append(f"Model 24h: P(spadek) {probs[0]:.0%} > P(wzrost) {probs[2]:.0%}")
            cons["LONG"].append("Prognoza modelu wskazuje przewagę spadku")
        else:
            for d in ("LONG", "SHORT"):
                cons[d].append("Prognoza modelu nie wskazuje przewagi kierunku")
    else:
        for d in ("LONG", "SHORT"):
            cons[d].append("Brak wiarygodnej prognozy")
    if ctx.get("atr_pct_pctile", 0.5) > 0.8:
        for d in ("LONG", "SHORT"):
            cons[d].append("Zmienność w górnych 20% historii – szersze stopy, większe ryzyko poślizgu")
    for d, key in (("LONG", "rr_long"), ("SHORT", "rr_short")):
        rr = ctx.get(key, np.nan)
        if np.isfinite(rr):
            (pros if rr >= 2 else cons)[d].append(f"R/R do najbliższego poziomu: {rr:.2f}")
    if ctx.get("spread_bp", 0) > 10:
        for d in ("LONG", "SHORT"):
            cons[d].append(f"Szeroki spread {ctx['spread_bp']:.1f} bp")
    if not ctx.get("data_ok", True):
        for d in ("LONG", "SHORT"):
            cons[d].append("Dane nieaktualne lub wadliwe")
    cons["SHORT"].append("SHORT wymaga instrumentu z krótką sprzedażą (na spocie bez dźwigni niedostępny)")
    return pros, cons


# ---------------------------------------------------------------------------
# Scenariusze transakcji
# ---------------------------------------------------------------------------
def trade_scenario(direction: str, price: float, atr: float, levels: dict, costs: Costs,
                   qty: float, ema20: float, ema50: float) -> dict:
    sgn = 1 if direction == "LONG" else -1
    sup = [l for l, _ in levels.get("supports", [])]
    res = [l for l, _ in levels.get("resistances", [])]
    entry = price
    # Stop: za najbliższym poziomem strukturalnym (0,25 ATR bufora), jeśli w rozsądnej odległości; inaczej 1,5 ATR
    struct = (sup[0] - 0.25 * atr) if (sgn > 0 and sup) else ((res[0] + 0.25 * atr) if (sgn < 0 and res) else None)
    if struct is not None and 0.8 * atr <= abs(entry - struct) <= 3 * atr:
        sl, sl_method = struct, "za najbliższym poziomem strukturalnym (+0,25 ATR bufora)"
    else:
        sl, sl_method = entry - sgn * 1.5 * atr, "1,5 × ATR od wejścia"
    r = abs(entry - sl)
    tps = [entry + sgn * k * r for k in (1, 2, 3)]
    target_lvls = res if sgn > 0 else sup
    rr_level = (abs(target_lvls[0] - entry) / r) if target_lvls else np.nan

    rows = []
    for name, px in [("SL", sl), ("TP1", tps[0]), ("TP2", tps[1]), ("TP3", tps[2])]:
        gross = sgn * (px - entry) * qty
        cost = qty * entry * costs.per_side + qty * px * costs.per_side
        net = gross - cost
        rows.append({"poziom": name, "cena": px, "zmiana_%": sgn * (px - entry) / entry * 100,
                     "wynik_brutto_USDT": gross, "koszty_USDT": cost, "wynik_netto_USDT": net,
                     "wynik_netto_%": net / (qty * entry) * 100 if qty > 0 else np.nan})
    tbl = pd.DataFrame(rows)
    loss = -tbl.loc[0, "wynik_netto_USDT"]
    tbl["R/R_netto"] = tbl["wynik_netto_USDT"] / loss if loss > 0 else np.nan
    if sgn > 0:
        confirm = f"Zamknięcie świecy 1h powyżej {max(entry, ema20):,.2f} (max z ceny i EMA20) przy rosnącym wolumenie"
        invalid = f"Zamknięcie świecy 4h poniżej {sl:,.2f}" + (
            f" lub poniżej EMA50 ({ema50:,.2f})" if entry > ema50 > sl else "")
    else:
        confirm = f"Zamknięcie świecy 1h poniżej {min(entry, ema20):,.2f} (min z ceny i EMA20) przy rosnącym wolumenie"
        invalid = f"Zamknięcie świecy 4h powyżej {sl:,.2f}" + (
            f" lub powyżej EMA50 ({ema50:,.2f})" if entry < ema50 < sl else "")
    return {
        "kierunek": direction, "wejście": entry, "stop_loss": sl, "metoda_SL": sl_method, "R": r,
        "tp": tps, "tabela": tbl, "potwierdzenie": confirm, "unieważnienie": invalid,
        "trailing": f"Po TP1 przesuń SL na próg rentowności (wejście ± koszty), następnie trailing 2 × ATR "
                    f"({2 * atr:,.2f}) od ekstremum ceny.",
        "rr_do_poziomu": rr_level,
    }


# ---------------------------------------------------------------------------
# Kalkulator kapitału
# ---------------------------------------------------------------------------
def position_size(capital: float, risk_pct: float, entry: float, stop: float, costs: Costs,
                  atr: float | None = None) -> dict:
    """Wielkość pozycji bez dźwigni: ryzyko = kapitał × risk_pct, łącznie z kosztami wejścia i wyjścia."""
    if capital <= 0 or entry <= 0 or stop <= 0 or entry == stop:
        return {"błąd": "Nieprawidłowe dane wejściowe (kapitał, wejście, SL)"}
    risk_amt = capital * risk_pct / 100
    per_unit = abs(entry - stop) + entry * costs.per_side + stop * costs.per_side
    qty = risk_amt / per_unit
    capped = False
    max_qty = capital / (entry * (1 + costs.per_side))
    if qty > max_qty:
        qty, capped = max_qty, True
    notional = qty * entry
    max_loss = qty * per_unit
    out = {
        "ryzyko_docelowe_USDT": risk_amt, "ilość_ETH": qty, "wartość_pozycji_USDT": notional,
        "udział_kapitału_%": notional / capital * 100, "maks_strata_USDT": max_loss,
        "maks_strata_%_kapitału": max_loss / capital * 100, "ograniczono_brak_dźwigni": capped,
        "dystans_SL_%": abs(entry - stop) / entry * 100,
    }
    if atr:
        gap_loss = qty * (abs(entry - stop) + atr) + qty * (entry + stop) * costs.per_side
        out["strata_przy_luce_1ATR_USDT"] = gap_loss
        out["strata_przy_luce_1ATR_%"] = gap_loss / capital * 100
    return out


def open_positions_risk(positions: list[dict], capital: float, costs: Costs) -> dict:
    total = 0.0
    rows = []
    for p in positions:
        try:
            q, e, s = float(p["ilość_ETH"]), float(p["wejście"]), float(p["SL"])
        except (KeyError, TypeError, ValueError):
            continue
        risk = q * (abs(e - s) + (e + s) * costs.per_side)
        total += risk
        rows.append({**p, "ryzyko_USDT": risk})
    return {"pozycje": rows, "łączne_ryzyko_USDT": total,
            "łączne_ryzyko_%": total / capital * 100 if capital > 0 else np.nan}
