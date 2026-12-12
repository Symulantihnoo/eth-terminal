"""🎣 Łowca dołków – sygnał po spadku z odbiciem, brak sygnału bez paniki, przerwa między sygnałami."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eth import dip, indicators as ind  # noqa: E402


def _series(path):
    idx = pd.date_range("2026-10-01", periods=len(path), freq="h")
    c = np.asarray(path, float)
    df = pd.DataFrame({"open": c, "high": c * 1.002, "low": c * 0.998, "close": c, "volume": 1.0}, index=idx)
    return ind.add_all(df)


def _crash_and_bounce():
    flat = [2000.0] * 250
    crash = list(np.linspace(2000, 1700, 30))           # −15% w 30 h -> RSI nisko
    bottom = [1700.0] * 3
    bounce = list(np.linspace(1700, 1780, 10))           # +4.7% -> RSI w górę, cena nad EMA20
    after = [1780.0] * 60
    return flat + crash + bottom + bounce + after


def test_signal_after_crash_and_bounce():
    h = _series(_crash_and_bounce())
    sig = dip.signals(h)
    assert sig.sum() == 1
    t = sig[sig].index[0]
    assert t > h.index[280]  # dopiero po odbiciu, nie w trakcie spadku
    live = dip.live_signal(h.loc[:t])
    assert live is not None and live["dd_pct"] <= -10 and live["stop"] < live["price"]
    assert "ŁOWCA" in dip.message(live, 4.1) and "zł" in dip.message(live, 4.1)


def test_no_signal_without_drop():
    h = _series([2000 + 5 * np.sin(i / 5) for i in range(400)])
    assert dip.signals(h).sum() == 0
    assert dip.live_signal(h) is None


def test_cooldown_between_signals():
    p = _crash_and_bounce()
    p2 = p + list(np.linspace(1780, 1500, 20)) + [1500.0] * 3 + list(np.linspace(1500, 1580, 10)) + [1580.0] * 30
    sig = dip.signals(_series(p2))
    idx = np.flatnonzero(sig.values)
    assert len(idx) >= 1 and all(np.diff(idx) >= dip.COOLDOWN_H)
