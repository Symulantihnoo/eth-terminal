"""🎣 Łowca dołków – odważniejszy, RYZYKOWNY tryb: sygnał po mocnym spadku, gdy pojawiają się oznaki odbicia.

Reguły ustalone z góry (nie dopasowane do wyników), liczone na zamkniętych świecach 1h:
  1. mocny spadek: cena ≥ 10% poniżej najwyższej ceny z ostatnich 7 dni,
  2. była panika: RSI(1h) spadł poniżej 30 w ciągu ostatnich 24 h,
  3. oznaki odbicia: RSI wrócił powyżej 35 i rośnie (wyżej niż 3 h temu), a cena zamknęła się nad średnią EMA20 (1h),
  4. bez gonienia ceny: najwyżej 8% nad dołkiem z ostatnich 24 h.
Sygnał = moment, gdy wszystkie warunki zaczynają być spełnione; kolejny nie wcześniej niż po 24 h.
Łapanie spadającego noża: często cena spada dalej – dlatego zawsze ze stop lossem. Nie porada inwestycyjna.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DD_PCT = 10.0      # spadek od szczytu 7 dni
RSI_PANIC = 30.0
RSI_BACK = 35.0
MAX_ABOVE_LOW = 8.0
COOLDOWN_H = 24

RULES = [
    f"Cena co najmniej {DD_PCT:.0f}% poniżej szczytu z ostatnich 7 dni",
    f"W ostatnich 24 h była panika (RSI 1h poniżej {RSI_PANIC:.0f})",
    f"Odbicie: RSI wrócił powyżej {RSI_BACK:.0f} i rośnie, cena nad średnią EMA20 (1h)",
    f"Cena najwyżej {MAX_ABOVE_LOW:.0f}% nad dołkiem z 24 h (bez gonienia)",
]


def conditions(h1i: pd.DataFrame) -> pd.DataFrame:
    """Warunki dla każdej świecy 1h (h1i = świece zamknięte ze wskaźnikami z indicators.add_all)."""
    c = h1i["close"]
    hi7 = h1i["high"].rolling(168, min_periods=100).max()
    lo24 = h1i["low"].rolling(24).min()
    rsi = h1i["rsi"]
    out = pd.DataFrame(index=h1i.index)
    out["dd_pct"] = (c / hi7 - 1) * 100
    out["c_drop"] = out["dd_pct"] <= -DD_PCT
    out["c_panic"] = rsi.rolling(24).min() < RSI_PANIC
    out["c_bounce"] = (rsi > RSI_BACK) & (rsi > rsi.shift(3)) & (c > h1i["ema20"])
    out["c_nochase"] = c <= lo24 * (1 + MAX_ABOVE_LOW / 100)
    out["all"] = out[["c_drop", "c_panic", "c_bounce", "c_nochase"]].all(axis=1)
    return out


def signals(h1i: pd.DataFrame) -> pd.Series:
    """True w świecy, po której zamknięciu pojawia się nowy sygnał (z przerwą COOLDOWN_H)."""
    cond = conditions(h1i)["all"].fillna(False).values
    out = np.zeros(len(cond), dtype=bool)
    last = -10 ** 9
    for i in range(len(cond)):
        if cond[i] and not (i > 0 and cond[i - 1]) and i - last >= COOLDOWN_H:
            out[i] = True
            last = i
    return pd.Series(out, index=h1i.index)


def timeline(h1i: pd.DataFrame, dDi: pd.DataFrame, start: pd.Timestamp) -> pd.DataFrame:
    """Oś czasu w formacie replay (indeks = koniec świecy): code BUY przy sygnale, inaczej NO."""
    sig = signals(h1i)
    cond = conditions(h1i)
    atr_d = dDi["atr_pct"]
    rows = []
    for t in h1i.index[h1i.index >= start]:
        t_end = t + pd.Timedelta(hours=1)
        a = atr_d[atr_d.index + pd.Timedelta(days=1) <= t_end]
        rows.append({"t": t_end, "price": float(h1i.loc[t, "close"]), "code": "BUY" if sig.loc[t] else "NO",
                     "overall": float(cond.loc[t, ["c_drop", "c_panic", "c_bounce", "c_nochase"]].sum() * 25),
                     "atr_d_pct": float(a.iloc[-1]) if len(a) else 3.0, "trend_1D": 0,
                     "dd_pct": float(cond.loc[t, "dd_pct"])})
    return pd.DataFrame(rows).set_index("t")


def live_signal(h1i: pd.DataFrame, lookback: int = 3) -> dict | None:
    """Najnowszy sygnał z ostatnich `lookback` zamkniętych świec (dla bota; bot w chmurze sprawdza co 5–15 min)."""
    if len(h1i) < 200:
        return None
    sig = signals(h1i).tail(lookback)
    if not sig.any():
        return None
    t = sig[sig].index[-1]
    cond = conditions(h1i).loc[t]
    row = h1i.loc[t]
    lo24 = float(h1i.loc[:t, "low"].tail(24).min())
    return {"t": t, "price": float(row["close"]), "dd_pct": float(cond["dd_pct"]), "low24": lo24,
            "rsi": float(row["rsi"]), "atr": float(row["atr"]), "stop": lo24 - 0.5 * float(row["atr"])}


def message(sig: dict, rate: float | None = None) -> str:
    """Treść powiadomienia (HTML)."""
    def m(x):
        s = f"{x:,.0f} $".replace(",", " ")
        return s + (f" (≈ {x * rate:,.0f} zł)".replace(",", " ") if rate else "")
    stop_pct = (sig["stop"] / sig["price"] - 1) * 100
    return (f"🎣 <b>ŁOWCA DOŁKÓW – możliwe odbicie</b> (tryb ryzykowny)\n"
            f"ETH spadło {sig['dd_pct']:.0f}% od szczytu z 7 dni i pojawiły się pierwsze oznaki odbicia "
            f"(RSI {sig['rsi']:.0f}, cena nad EMA20 1h).\n\n"
            f"Cena: <b>{m(sig['price'])}</b>\nDołek z 24 h: {m(sig['low24'])}\n"
            f"Jeśli wchodzisz – stop loss pod dołkiem: <b>{m(sig['stop'])}</b> ({stop_pct:+.1f}%).\n\n"
            "⚠ To łapanie spadającego noża: na historii taki sygnał często się mylił (sprawdź zakładkę "
            "„Nie dla psa dla pana to”). Tylko mała kwota, której stratę zniesiesz. Nie porada inwestycyjna.\n"
            "Wyłączysz te wiadomości: /dolki wyl")
