"""Probabilistyczne prognozy scenariuszy: WZROST / KONSOLIDACJA / SPADEK.

Metoda (udokumentowana):
1. Etykieta dla świecy t: zwrot r = close[t+h]/close[t] - 1.
   r > +próg -> WZROST, r < -próg -> SPADEK, w przeciwnym razie KONSOLIDACJA.
   Klasy są rozłączne i wyczerpujące => prawdopodobieństwa sumują się do 100%.
2. Cechy w chwili t liczone tylko z danych <= t (zamknięte świece): zwroty, RSI, MACD, odległości od EMA
   w jednostkach ATR, ATR%, pozycja w Bollingerze, ADX, z-score wolumenu, reżim zmienności.
3. Model: wielomianowa regresja logistyczna (standaryzacja + regularyzacja L2).
4. Walidacja walk-forward z „purge” = h świec między zbiorem uczącym a testowym (etykiety
   nakładają się w czasie – bez purge powstaje przeciek danych).
5. Model bazowy: częstości klas w oknie uczącym (klimatologia).
6. Kalibracja: mieszanka p = w*model + (1-w)*bazowy. Wagę w wybieramy na 1. połowie
   predykcji out-of-sample, a oceniamy na 2. połowie (zagnieżdżenie – uczciwa ocena).
7. Niepewność: bootstrap blokowy zbioru uczącego (B modeli) -> przedział 10–90 percentyla.
8. Brak prognozy, gdy dane są nieaktualne/wadliwe lub próbka zbyt mała.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from . import indicators as ind

CLASSES = ["SPADEK", "KONSOLIDACJA", "WZROST"]  # 0, 1, 2

# horyzont -> (interwał danych, liczba świec h, domyślny próg %)
HORIZONS = {
    "1h": ("1h", 1, 0.5),
    "4h": ("1h", 4, 1.0),
    "24h": ("1h", 24, 2.5),
    "7d": ("1D", 7, 5.0),
}

MIN_TRAIN = 300


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    d = ind.add_all(df)
    c = d["close"]
    lr = np.log(c).diff()
    f = pd.DataFrame(index=d.index)
    for k in (1, 3, 6, 12, 24):
        f[f"ret_{k}"] = np.log(c / c.shift(k))
    f["rsi"] = d["rsi"] / 100 - 0.5
    f["macd_h"] = d["hist"] / c * 100
    for n in (20, 50, 200):
        f[f"dist_ema{n}"] = (c - d[f"ema{n}"]) / d["atr"]
    f["atr_pct"] = d["atr_pct"]
    rng = (d["bb_up"] - d["bb_lo"]).replace(0, np.nan)
    f["bb_pos"] = (c - d["bb_lo"]) / rng - 0.5
    f["bb_width"] = d["bb_width"]
    f["adx"] = d["adx"] / 100
    f["di_diff"] = (d["+di"] - d["-di"]) / 100
    f["vol_z"] = d["vol_z"].clip(-5, 5)
    f["vol_regime"] = lr.rolling(24).std() / lr.rolling(168).std()
    return f.replace([np.inf, -np.inf], np.nan)


def make_labels(close: pd.Series, h: int, thr_pct: float) -> pd.Series:
    fwd = close.shift(-h) / close - 1
    y = pd.Series(1, index=close.index, dtype=float)
    y[fwd > thr_pct / 100] = 2
    y[fwd < -thr_pct / 100] = 0
    y[fwd.isna()] = np.nan
    return y


def brier(p: np.ndarray, y: np.ndarray) -> float:
    onehot = np.eye(3)[y.astype(int)]
    return float(np.mean(np.sum((p - onehot) ** 2, axis=1)))


def _model():
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.3, max_iter=2000))


def _fit_predict(Xtr, ytr, Xte) -> np.ndarray:
    """Dopasowanie z obsługą brakujących klas w zbiorze uczącym."""
    present = np.unique(ytr).astype(int)
    out = np.zeros((len(Xte), 3))
    if len(present) == 1:
        out[:, present[0]] = 1.0
        return out
    m = _model().fit(Xtr, ytr)
    p = m.predict_proba(Xte)
    for j, cls in enumerate(m.classes_.astype(int)):
        out[:, cls] = p[:, j]
    return out


def _base_probs(ytr: np.ndarray) -> np.ndarray:
    counts = np.bincount(ytr.astype(int), minlength=3).astype(float) + 1.0  # wygładzanie Laplace'a
    return counts / counts.sum()


@dataclass
class ForecastResult:
    horizon: str
    threshold: float
    reliable: bool
    reason: str = ""
    probs: Optional[np.ndarray] = None        # skalibrowane [spadek, konsolidacja, wzrost]
    lo: Optional[np.ndarray] = None           # 10. percentyl
    hi: Optional[np.ndarray] = None           # 90. percentyl
    base: Optional[np.ndarray] = None
    raw_model: Optional[np.ndarray] = None
    weight: float = 0.0
    metrics: dict = field(default_factory=dict)
    calibration: Optional[pd.DataFrame] = None
    as_of: Optional[pd.Timestamp] = None
    price: float = float("nan")
    oos: Optional[pd.DataFrame] = None        # predykcje out-of-sample (do backtestu)


def walk_forward(X: pd.DataFrame, y: pd.Series, h: int, n_folds: int = 6, test_frac: float = 0.45):
    """Zwraca DataFrame predykcji out-of-sample: p_model(3), p_base(3), y."""
    n = len(X)
    start = int(n * (1 - test_frac))
    edges = np.linspace(start, n, n_folds + 1).astype(int)
    rows = []
    for a, b in zip(edges[:-1], edges[1:]):
        tr_end = a - h  # purge: etykiety uczące nie mogą sięgać okresu testowego
        if tr_end < MIN_TRAIN or b <= a:
            continue
        Xtr, ytr = X.iloc[:tr_end].values, y.iloc[:tr_end].values
        Xte, yte = X.iloc[a:b].values, y.iloc[a:b].values
        pm = _fit_predict(Xtr, ytr, Xte)
        pb = np.tile(_base_probs(ytr), (len(Xte), 1))
        for i in range(len(Xte)):
            rows.append([X.index[a + i], *pm[i], *pb[i], yte[i]])
    cols = ["time", "m0", "m1", "m2", "b0", "b1", "b2", "y"]
    return pd.DataFrame(rows, columns=cols).set_index("time")


def calibration_table(p: np.ndarray, y: np.ndarray, bins: int = 10) -> pd.DataFrame:
    """Krzywa kalibracji (wszystkie klasy razem): przewidywane vs obserwowane częstości."""
    onehot = np.eye(3)[y.astype(int)]
    pp, oo = p.ravel(), onehot.ravel()
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(pp, edges) - 1, 0, bins - 1)
    rows = []
    for k in range(bins):
        mask = idx == k
        if mask.sum() >= 5:
            rows.append({"przewidywane": pp[mask].mean(), "obserwowane": oo[mask].mean(), "n": int(mask.sum())})
    return pd.DataFrame(rows)


def forecast(df: pd.DataFrame, horizon: str, thr_pct: float, data_ok: bool = True,
             data_reason: str = "", n_boot: int = 20, seed: int = 7) -> ForecastResult:
    tf, h, _ = HORIZONS[horizon]
    res = ForecastResult(horizon=horizon, threshold=thr_pct, reliable=False)
    if not data_ok:
        res.reason = f"Dane niewiarygodne: {data_reason}"
        return res
    if "closed" in df.columns:
        df = df[df["closed"]]
    df = df.drop(columns=[c for c in ("closed",) if c in df.columns])
    if len(df) < MIN_TRAIN + 250:
        res.reason = f"Za mało historii ({len(df)} świec {tf})"
        return res

    X = build_features(df)
    y = make_labels(df["close"], h, thr_pct)
    valid = X.notna().all(axis=1)
    X_lab = X[valid & y.notna()]
    y_lab = y[valid & y.notna()]
    if len(X_lab) < MIN_TRAIN + 100:
        res.reason = "Za mało kompletnych obserwacji do uczenia"
        return res

    oos = walk_forward(X_lab, y_lab, h)
    if len(oos) < 100:
        res.reason = "Za mało predykcji out-of-sample do walidacji"
        return res
    pm, pb, yy = oos[["m0", "m1", "m2"]].values, oos[["b0", "b1", "b2"]].values, oos["y"].values

    # Kalibracja zagnieżdżona: wybór wagi na 1. połowie, ocena na 2. połowie
    half = len(oos) // 2
    grid = np.linspace(0, 1, 21)
    w = float(grid[np.argmin([brier(g * pm[:half] + (1 - g) * pb[:half], yy[:half]) for g in grid])])
    pc2 = w * pm[half:] + (1 - w) * pb[half:]
    b_model, b_base, b_cal = brier(pm[half:], yy[half:]), brier(pb[half:], yy[half:]), brier(pc2, yy[half:])
    acc_dir = _direction_accuracy(pc2, yy[half:])
    res.metrics = {
        "brier_model": b_model, "brier_bazowy": b_base, "brier_skalibrowany": b_cal,
        "skill_vs_bazowy": 1 - b_cal / b_base if b_base > 0 else np.nan,
        "trafnosc_kierunku": acc_dir["acc"], "n_kierunkowych": acc_dir["n"],
        "n_oos": int(len(oos) - half), "waga_modelu": w,
        "czestosci_oos": np.bincount(yy[half:].astype(int), minlength=3) / (len(oos) - half),
    }
    res.calibration = calibration_table(pc2, yy[half:])
    res.weight = w
    pcal_all = w * pm + (1 - w) * pb
    res.oos = oos.assign(c0=pcal_all[:, 0], c1=pcal_all[:, 1], c2=pcal_all[:, 2])

    # Model finalny – uczony na wszystkich oznaczonych danych, predykcja dla ostatniej zamkniętej świecy
    x_now = X[valid].iloc[[-1]]
    if x_now.index[0] != df.index[-1]:
        res.reason = "Brak kompletnych cech dla ostatniej świecy"
        return res
    Xa, ya = X_lab.values, y_lab.values
    p_model = _fit_predict(Xa, ya, x_now.values)[0]
    base = _base_probs(ya)
    probs = w * p_model + (1 - w) * base

    rng = np.random.default_rng(seed)
    block = max(24, h * 4)
    n = len(Xa)
    boots = []
    for _ in range(n_boot):
        starts = rng.integers(0, max(1, n - block), size=int(np.ceil(n / block)))
        idx = np.concatenate([np.arange(s, min(s + block, n)) for s in starts])[:n]
        pb_ = _fit_predict(Xa[idx], ya[idx], x_now.values)[0]
        boots.append(w * pb_ + (1 - w) * _base_probs(ya[idx]))
    boots = np.array(boots)

    res.probs = probs / probs.sum()
    res.lo, res.hi = np.percentile(boots, 10, axis=0), np.percentile(boots, 90, axis=0)
    res.base, res.raw_model = base, p_model
    res.as_of = df.index[-1]
    res.price = float(df["close"].iloc[-1])
    res.reliable = True
    if res.metrics["skill_vs_bazowy"] <= 0:
        res.reason = ("Model nie poprawia modelu bazowego out-of-sample – prognoza ≈ historyczne częstości "
                      "(niska wartość informacyjna).")
    return res


def _direction_accuracy(p: np.ndarray, y: np.ndarray) -> dict:
    """Trafność kierunku: tylko przypadki, gdy model wskazuje WZROST lub SPADEK jako najbardziej prawdopodobny
    i faktycznie wystąpił ruch kierunkowy (wzrost/spadek)."""
    pred = p.argmax(axis=1)
    mask = (pred != 1) & (y != 1)
    if mask.sum() == 0:
        return {"acc": np.nan, "n": 0}
    return {"acc": float((pred[mask] == y[mask]).mean()), "n": int(mask.sum())}
