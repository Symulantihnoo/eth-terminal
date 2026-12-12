"""Backtest na żywej historii (wymaga internetu): python tests/live_backtest.py – SYMULACJA."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eth import backtest as bt, data as dt, forecast as fc, risk as rk  # noqa: E402

pd.set_option("display.width", 200)
costs = rk.Costs(fee_pct=0.40, spread_bp=1.0, slippage_bp=5.0)
for hz in ("1h", "4h", "24h", "7d"):
    tf, h, thr = fc.HORIZONS[hz]
    hist = dt.get_ohlcv("ETH/USD", tf, history=3000 if tf == "1h" else 1500)
    r = fc.forecast(hist.df, hz, thr, n_boot=3)
    if not r.reliable:
        print(hz, "brak prognozy", r.reason)
        continue
    res = bt.run_all(hist.df, r.oos, h, costs, edge=0.10)
    print(f"\n=== {hz} OOS {res['okres'][0]:%Y-%m-%d} -> {res['okres'][1]:%Y-%m-%d}")
    print(res["tabela"].round(2).to_string(index=False))
