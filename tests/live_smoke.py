"""Test na żywych danych (wymaga internetu): python tests/live_smoke.py"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eth import data as dt, forecast as fc  # noqa: E402

t0 = time.time()
tk = dt.get_tickers()
print("TICKER", tk.source, {k: v.get("last") for k, v in tk.raw.items() if not k.startswith("_")}, tk.raw.get("_crosscheck"), tk.warnings)
book, b, a = dt.get_orderbook()
print("BOOK spread_bp=%.2f depth1%%=%.0f" % (book["spread_bp"], book["bid_depth_usd_1.0"] + book["ask_depth_usd_1.0"]))
for tf in dt.TIMEFRAMES:
    f = dt.get_ohlcv("ETH/USD", tf)
    print("OHLCV", tf, len(f.df), f.df.index[-1], f.source, "stale" if f.stale else "ok", f.warnings)
for tf, n in (("1h", 3000), ("1D", 1500)):
    h = dt.get_ohlcv("ETH/USD", tf, history=n)
    print("HIST", tf, len(h.df), h.df.index[0], "->", h.df.index[-1], h.source, h.warnings)
    for hz, (htf, _, thr) in fc.HORIZONS.items():
        if htf != tf:
            continue
        r = fc.forecast(h.df, hz, thr, n_boot=10)
        print("FC", hz, r.reliable, r.reason, None if r.probs is None else r.probs.round(3),
              {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.metrics.items() if k != "czestosci_oos"})
print("czas %.1fs" % (time.time() - t0))
