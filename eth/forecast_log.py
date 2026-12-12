"""Dziennik prognoz: zapis każdej prognozy i rozliczanie po upływie horyzontu (rzeczywiste ceny z API)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .data import DATA_DIR, TIMEFRAMES
from .forecast import CLASSES, calibration_table

LOG_PATH = DATA_DIR / "forecast_log.csv"
COLS = ["zapisano", "horyzont", "interwał", "h_świec", "próg_%", "świeca_bazowa", "cena_bazowa",
        "p_spadek", "p_konsolidacja", "p_wzrost", "czas_docelowy", "rozliczono", "cena_docelowa",
        "zwrot_%", "wynik"]


def load(path: Path = LOG_PATH) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLS)
    df = pd.read_csv(path)
    for c in ("zapisano", "świeca_bazowa", "czas_docelowy"):
        df[c] = pd.to_datetime(df[c], utc=True, errors="coerce")
    df["wynik"] = df["wynik"].astype(object).where(df["wynik"].notna(), "")
    df["rozliczono"] = df["rozliczono"].astype(str).str.lower().isin(["true", "1"])
    return df


def save(df: pd.DataFrame, path: Path = LOG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_csv(tmp, index=False)
    tmp.replace(path)


def log_forecast(res, tf: str, h: int, path: Path = LOG_PATH) -> bool:
    """Zapisuje prognozę (jedna na horyzont i świecę bazową). Zwraca True, jeśli dodano wpis."""
    if not res.reliable or res.probs is None:
        return False
    df = load(path)
    base_ts = pd.Timestamp(res.as_of)
    dup = (df["horyzont"] == res.horizon) & (df["świeca_bazowa"] == base_ts) & (df["próg_%"] == res.threshold)
    if len(df) and dup.any():
        return False
    step = pd.Timedelta(minutes=TIMEFRAMES[tf])
    row = {
        "zapisano": pd.Timestamp.now(tz="UTC"), "horyzont": res.horizon, "interwał": tf, "h_świec": h,
        "próg_%": res.threshold, "świeca_bazowa": base_ts, "cena_bazowa": res.price,
        "p_spadek": res.probs[0], "p_konsolidacja": res.probs[1], "p_wzrost": res.probs[2],
        # cena bazowa = zamknięcie świecy bazowej (czas base+step); cel = zamknięcie świecy base+h*step
        "czas_docelowy": base_ts + step * (h + 1), "rozliczono": False, "cena_docelowa": np.nan,
        "zwrot_%": np.nan, "wynik": "",
    }
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True) if len(df) else pd.DataFrame([row])
    save(df, path)
    return True


def settle(candles: dict[str, pd.DataFrame], path: Path = LOG_PATH) -> int:
    """Rozlicza prognozy, dla których zamknęła się świeca docelowa. candles: {interwał: df}."""
    df = load(path)
    if df.empty:
        return 0
    n = 0
    for i, r in df[~df["rozliczono"].astype(bool)].iterrows():
        c = candles.get(r["interwał"])
        if c is None or c.empty:
            continue
        step = pd.Timedelta(minutes=TIMEFRAMES[r["interwał"]])
        target_open = r["świeca_bazowa"] + step * int(r["h_świec"])
        if target_open not in c.index:
            continue
        if "closed" in c.columns and not bool(c.loc[target_open, "closed"]):
            continue
        px = float(c.loc[target_open, "close"])
        ret = (px / r["cena_bazowa"] - 1) * 100
        thr = r["próg_%"]
        outcome = "WZROST" if ret > thr else ("SPADEK" if ret < -thr else "KONSOLIDACJA")
        df.loc[i, ["rozliczono", "cena_docelowa", "zwrot_%", "wynik"]] = [True, px, ret, outcome]
        n += 1
    if n:
        save(df, path)
    return n


def evaluate(df: pd.DataFrame) -> dict:
    s = df[df["rozliczono"].astype(bool)]
    if s.empty:
        return {"n": 0}
    p = s[["p_spadek", "p_konsolidacja", "p_wzrost"]].values.astype(float)
    y = s["wynik"].map({c: i for i, c in enumerate(CLASSES)}).values.astype(int)
    onehot = np.eye(3)[y]
    br = float(np.mean(np.sum((p - onehot) ** 2, axis=1)))
    # bazowy odniesienia: jednostajny rozkład 1/3
    br_unif = float(np.mean(np.sum((np.full_like(p, 1 / 3) - onehot) ** 2, axis=1)))
    pred = p.argmax(axis=1)
    mask = (pred != 1) & (y != 1)
    out = {"n": int(len(s)), "brier": br, "brier_jednostajny": br_unif,
           "trafność_klasy_%": float((pred == y).mean() * 100),
           "trafność_kierunku_%": float((pred[mask] == y[mask]).mean() * 100) if mask.any() else np.nan,
           "n_kierunkowych": int(mask.sum()), "kalibracja": calibration_table(p, y, bins=5)}
    out["per_horyzont"] = s.groupby("horyzont").apply(
        lambda g: pd.Series({"n": len(g), "brier": float(np.mean(np.sum(
            (g[["p_spadek", "p_konsolidacja", "p_wzrost"]].values.astype(float)
             - np.eye(3)[g["wynik"].map({c: i for i, c in enumerate(CLASSES)}).values.astype(int)]) ** 2, axis=1)))}))
    return out
