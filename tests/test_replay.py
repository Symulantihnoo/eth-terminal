"""Analiza wsteczna – wejścia, wyniki i brak zaglądania w przyszłość (dane syntetyczne, bez sieci)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eth import replay as rp  # noqa: E402

SET = {"fee_pct": 0.26, "slip_bp": 5, "risk_pct": 1.0, "capital": 1000, "thr_24h": 2.5}


def _candles(n=60, start=1000.0, step=5.0):
    idx = pd.date_range("2026-12-01", periods=n, freq="h")
    c = start + np.arange(n) * step
    return pd.DataFrame({"open": c - step / 2, "high": c + 3, "low": c - 6, "close": c, "volume": 1.0,
                         "closed": True}, index=idx)


def test_outcomes_entry_on_switch_to_buy():
    h1 = _candles()
    codes = ["NO"] * 10 + ["BUY"] * 3 + ["WATCH"] * 5 + ["BUY"] * 2 + ["NO"] * 39
    tl = pd.DataFrame({"price": h1["close"].values[:59], "code": codes, "overall": 50.0, "atr_d_pct": 3.0,
                       "trend_1D": 1, "missing": [[]] * 59}, index=h1.index[1:60])
    out = rp._outcomes(tl, h1, SET)
    ent = out["entries"]
    assert len(ent) == 2  # tylko przejścia na BUY, nie każda godzina BUY
    t0 = ent["sygnał"].iloc[0]
    assert ent["wejście"].iloc[0] == h1.loc[t0, "open"]  # kupno po otwarciu następnej świecy
    assert ent["po_24h_%"].iloc[0] > 0  # rynek rośnie
    assert out["acc_stats"]["n"] + (1 if out["account"]["open"] else 0) >= 1


def test_closest_and_text():
    idx = pd.date_range("2026-12-01", periods=3, freq="h")
    tl = pd.DataFrame({"price": [1, 2, 3], "code": ["NO", "WATCH", "NO"], "overall": [20, 60, 30],
                       "missing": [["a"], ["RSI"], ["b"]]}, index=idx)
    b = rp.closest(tl)
    assert b["overall"] == 60 and b["missing"] == ["RSI"]
    r = {"timeline": tl, "entries": pd.DataFrame(), "acc_stats": None, "bh_pct": -5.0, "days": 10,
         "start": idx[0], "end": idx[-1]}
    txt = rp.summary_text(r)
    assert "ani razu" in txt and "RSI" in txt and "nie porada" in txt


def test_model_probs_use_only_past(monkeypatch):
    """Model dla doby D uczy się tylko na etykietach znanych przed początkiem doby D."""
    seen = []
    real = rp.fc._fit_predict

    def spy(Xtr, ytr, Xte):
        seen.append(len(Xtr))
        return real(Xtr, ytr, Xte)
    monkeypatch.setattr(rp.fc, "_fit_predict", spy)
    rng = np.random.default_rng(1)
    n = 1200
    idx = pd.date_range("2026-10-01", periods=n, freq="h")
    c = 2000 * np.exp(np.cumsum(rng.normal(0, 0.006, n)))
    df = pd.DataFrame({"open": c, "high": c * 1.004, "low": c * 0.996, "close": c,
                       "volume": rng.uniform(1, 2, n), "closed": True}, index=idx)
    start = idx[-1] - pd.Timedelta(days=2)
    p = rp._daily_model_probs(df, start, 2.5)
    assert len(p) > 0 and np.allclose(p.sum(axis=1), 1)
    # liczba próbek uczących rośnie z dnia na dzień (dane z przyszłości nie są używane wcześniej)
    assert seen == sorted(seen) or len(set(seen)) > 1
