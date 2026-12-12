"""Wskaźniki analizy technicznej. Wszystkie liczone wyłącznie z danych do bieżącej świecy (bez patrzenia w przyszłość)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(dn != 0, 100.0)


def macd(close: pd.Series, fast=12, slow=26, signal=9) -> pd.DataFrame:
    m = ema(close, fast) - ema(close, slow)
    s = m.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": m, "signal": s, "hist": m - s})


def bollinger(close: pd.Series, n=20, k=2.0) -> pd.DataFrame:
    mid = close.rolling(n).mean()
    sd = close.rolling(n).std(ddof=0)
    return pd.DataFrame({"bb_mid": mid, "bb_up": mid + k * sd, "bb_lo": mid - k * sd,
                         "bb_width": (2 * k * sd) / mid})


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift()
    return pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n=14) -> pd.Series:
    return true_range(df).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def adx(df: pd.DataFrame, n=14) -> pd.DataFrame:
    up = df["high"].diff()
    dn = -df["low"].diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = true_range(df).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    pdi = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / tr
    mdi = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / tr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return pd.DataFrame({"adx": dx.ewm(alpha=1 / n, adjust=False, min_periods=n).mean(), "+di": pdi, "-di": mdi})


def hist_volatility(close: pd.Series, n: int, periods_per_year: float) -> pd.Series:
    """Zmienność historyczna (annualizowana, %) z log-zwrotów."""
    lr = np.log(close).diff()
    return lr.rolling(n).std() * np.sqrt(periods_per_year) * 100


def volume_zscore(vol: pd.Series, n=50) -> pd.Series:
    lv = np.log1p(vol)
    return (lv - lv.rolling(n).mean()) / lv.rolling(n).std()


def add_all(df: pd.DataFrame, periods_per_year: float = 365 * 24) -> pd.DataFrame:
    out = df.copy()
    c = out["close"]
    for n in (20, 50, 100, 200):
        out[f"ema{n}"] = ema(c, n)
    out["rsi"] = rsi(c)
    out = out.join(macd(c)).join(bollinger(c)).join(adx(out))
    out["atr"] = atr(out)
    out["atr_pct"] = out["atr"] / c * 100
    out["hv"] = hist_volatility(c, 30, periods_per_year)
    out["vol_z"] = volume_zscore(out["volume"])
    return out


# ---------------------------------------------------------------------------
# Trend, wsparcia/opory, wybicia
# ---------------------------------------------------------------------------
def trend_label(row: pd.Series) -> tuple[str, int]:
    """Zwraca (etykieta, wynik -3..+3). Etykiety tekstowe – kolor nie jest jedynym nośnikiem informacji."""
    score = 0
    if pd.notna(row.get("ema50")):
        score += 1 if row["close"] > row["ema50"] else -1
    if pd.notna(row.get("ema20")) and pd.notna(row.get("ema50")):
        score += 1 if row["ema20"] > row["ema50"] else -1
    if pd.notna(row.get("ema200")):
        score += 1 if row["close"] > row["ema200"] else -1
    strong = pd.notna(row.get("adx")) and row["adx"] >= 25
    if score >= 2:
        return ("▲ WZROSTOWY" + (" (silny)" if strong else ""), score)
    if score <= -2:
        return ("▼ SPADKOWY" + (" (silny)" if strong else ""), score)
    return ("◆ BOCZNY", score)


def pivots(df: pd.DataFrame, w: int = 5) -> tuple[pd.Series, pd.Series]:
    """Fraktalne szczyty/dołki. Pivot w t potwierdzony dopiero w t+w (nie używać w modelu na bieżąco)."""
    h, l = df["high"], df["low"]
    ph = h[(h == h.rolling(2 * w + 1, center=True).max())]
    pl = l[(l == l.rolling(2 * w + 1, center=True).min())]
    return ph, pl


def support_resistance(df: pd.DataFrame, n_levels: int = 3, lookback: int = 300) -> dict:
    d = df.tail(lookback)
    if len(d) < 30:
        return {"supports": [], "resistances": []}
    ph, pl = pivots(d)
    price = d["close"].iloc[-1]
    a = atr(d).iloc[-1]
    tol = (a if pd.notna(a) else price * 0.01) * 0.5
    levels = sorted(list(ph.values) + list(pl.values))
    clusters: list[list[float]] = []
    for lv in levels:
        if clusters and abs(lv - np.mean(clusters[-1])) <= tol:
            clusters[-1].append(lv)
        else:
            clusters.append([lv])
    lv_strength = [(float(np.mean(c)), len(c)) for c in clusters]
    sup = sorted([x for x in lv_strength if x[0] < price], key=lambda x: price - x[0])[:n_levels]
    res = sorted([x for x in lv_strength if x[0] > price], key=lambda x: x[0] - price)[:n_levels]
    return {"supports": sup, "resistances": res}


def breakouts(df: pd.DataFrame, n: int = 20, confirm_vol_z: float = 1.0, lookback: int = 10) -> list[dict]:
    """Wybicia z kanału Donchiana (n świec) i fałszywe wybicia (powrót do kanału w ciągu 3 świec).

    Kanał liczony z poprzednich świec (shift(1)) – brak look-ahead.
    """
    d = df.copy()
    d["dc_hi"] = d["high"].rolling(n).max().shift(1)
    d["dc_lo"] = d["low"].rolling(n).min().shift(1)
    vz = volume_zscore(d["volume"])
    events = []
    tail_idx = d.index[-(lookback + 3):]
    for i, ts in enumerate(d.index):
        if ts not in tail_idx:
            continue
        r = d.loc[ts]
        if pd.isna(r["dc_hi"]):
            continue
        direction = None
        if r["close"] > r["dc_hi"]:
            direction, level = "góra", r["dc_hi"]
        elif r["close"] < r["dc_lo"]:
            direction, level = "dół", r["dc_lo"]
        if direction is None:
            continue
        after = d.iloc[i + 1:i + 4]
        false = False
        if len(after):
            false = bool((after["close"] < level).any()) if direction == "góra" else bool((after["close"] > level).any())
        events.append({
            "czas": ts, "kierunek": direction, "poziom": float(level), "zamknięcie": float(r["close"]),
            "wolumen_z": float(vz.loc[ts]) if pd.notna(vz.loc[ts]) else np.nan,
            "potwierdzone_wolumenem": bool(pd.notna(vz.loc[ts]) and vz.loc[ts] >= confirm_vol_z),
            "fałszywe": false, "oczekuje": len(after) < 3 and not false,
        })
    return events


def volume_anomalies(df: pd.DataFrame, z: float = 2.5, last: int = 50) -> pd.DataFrame:
    vz = volume_zscore(df["volume"])
    d = df.assign(vol_z=vz).tail(last)
    return d[d["vol_z"].abs() >= z][["close", "volume", "vol_z"]]


def rolling_correlation(a: pd.Series, b: pd.Series, n: int) -> pd.Series:
    ra, rb = np.log(a).diff(), np.log(b).diff()
    j = pd.concat([ra, rb], axis=1, join="inner").dropna()
    return j.iloc[:, 0].rolling(n).corr(j.iloc[:, 1])
