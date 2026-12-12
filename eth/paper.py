"""Ćwiczenia na niby (paper trading) – wirtualne konto, NIE prawdziwe pieniądze.

Zasady (te same, co w zakładce „Prosta”, żeby wynik coś mówił o planie):
* „kupno” tylko w chwili sygnału wejścia bota (🟢 WARUNKI SPRZYJAJĄ KUPNU), gdy nie ma otwartej transakcji,
* wielkość: ryzyko = ustawiony % konta (do stop lossa, z opłatami), bez dźwigni (maks. cała gotówka),
* wyjście: stop loss / cel 1 (1/3) / cel 2 (1/3) / cel 3 (reszta) / stop ochronny po 1. celu – z eth/simple.py,
* realizm: cena z chwili sprawdzenia (co ~60 s), poślizg i prowizja przy każdej transakcji. Jeśli cena przeskoczy
  stop loss, „sprzedaż” jest po gorszej, aktualnej cenie – tak jak na prawdziwej giełdzie.
Konto działa tylko, gdy działa bot (komputer włączony). To symulacja – nie przedstawia realnych wyników.
"""
from __future__ import annotations

import json
import time
from typing import Optional

from . import simple as sp
from .data import DATA_DIR

PAPER_PATH = DATA_DIR / "paper.json"
CMD_PATH = DATA_DIR / "paper_cmd.json"  # polecenia z aplikacji (reset, wł./wył.) – wykonuje bot
SOLD_AT = {"TP1": 1 / 3, "TP2": 2 / 3, "TP3": 1.0, "SL": 1.0, "TRAIL": 1.0}
REASON = {"TP1": "cel 1", "TP2": "cel 2", "TP3": "cel 3", "SL": "stop loss", "TRAIL": "stop ochronny"}


def new_account(start_usd: float, price: float, now: float | None = None) -> dict:
    now = now or time.time()
    return {"start_usd": float(start_usd), "cash": float(start_usd), "start_price": float(price),
            "created": now, "enabled": True, "open": None, "closed": [], "equity_hist": [[now, float(start_usd)]]}


def load(path=PAPER_PATH) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def save(acc: dict, path=PAPER_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(acc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def pop_command(path=CMD_PATH) -> Optional[dict]:
    try:
        cmd = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    try:
        path.unlink()
    except OSError:
        pass
    return cmd


def write_command(cmd: dict, path=CMD_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cmd), encoding="utf-8")


def equity(acc: dict, price: float) -> float:
    o = acc.get("open")
    return acc["cash"] + (o["qty_left"] * price if o else 0.0)


def open_trade(acc: dict, price: float, atr_d_pct: float, risk_pct: float, fee_pct: float, slip_bp: float,
               now: float | None = None) -> Optional[dict]:
    """„Kupuje” na niby. Zwraca otwartą transakcję albo None (np. brak gotówki)."""
    if acc.get("open") or not acc.get("enabled", True):
        return None
    now = now or time.time()
    fill = price * (1 + slip_bp / 1e4)
    plan = sp.make_hold(fill, "USD", 0, atr_d_pct, fee_pct, now)
    eq = acc["cash"]
    loss_per_eth = fill - plan["sl"] * (1 - slip_bp / 1e4) + (fill + plan["sl"]) * fee_pct / 100
    qty = eq * risk_pct / 100 / loss_per_eth
    qty = min(qty, acc["cash"] / (fill * (1 + fee_pct / 100)))  # bez dźwigni
    if qty * fill < 10:  # za mało gotówki
        return None
    cost = qty * fill * (1 + fee_pct / 100)
    acc["cash"] -= cost
    plan["amount_eth"] = qty
    acc["open"] = {"plan": plan, "opened": now, "entry": fill, "qty": qty, "qty_left": qty, "cost": cost,
                   "proceeds": 0.0, "sold": 0.0, "sells": []}
    return acc["open"]


def step(acc: dict, price: float, peak: float, trend_scores: dict, fee_pct: float, slip_bp: float,
         now: float | None = None) -> list[dict]:
    """Sprawdza otwartą transakcję; wykonuje sprzedaże wg planu. Zwraca listę zdarzeń sprzedaży."""
    o = acc.get("open")
    if not o:
        return []
    now = now or time.time()
    ev = sp.evaluate(o["plan"], price, peak, None, trend_scores)
    target = SOLD_AT.get(ev["stage"])
    out: list[dict] = []
    if target is None or o["sold"] >= target - 1e-9:
        return out
    q = o["qty_left"] if target >= 1.0 else min(o["qty_left"], o["qty"] * (target - o["sold"]))
    fill = price * (1 - slip_bp / 1e4)
    got = q * fill * (1 - fee_pct / 100)
    acc["cash"] += got
    o["qty_left"] -= q
    o["proceeds"] += got
    o["sold"] = target
    o["sells"].append({"t": now, "stage": ev["stage"], "qty": q, "price": fill})
    e = {"stage": ev["stage"], "qty": q, "price": fill, "closed": False, "trade": o}
    if target >= 1.0 or o["qty_left"] <= 1e-12:
        pnl = o["proceeds"] - o["cost"]
        rec = {"opened": o["opened"], "closed": now, "entry": o["entry"], "qty": o["qty"],
               "avg_exit": sum(s["qty"] * s["price"] for s in o["sells"]) / o["qty"],
               "pnl_usd": pnl, "pnl_pct": pnl / o["cost"] * 100, "reason": REASON[ev["stage"]],
               "stages": [s["stage"] for s in o["sells"]]}
        acc["closed"].append(rec)
        acc["open"] = None
        acc.setdefault("equity_hist", []).append([now, acc["cash"]])
        e.update(closed=True, record=rec)
    out.append(e)
    return out


def stats(acc: dict, price: float) -> dict:
    cl = acc.get("closed", [])
    eq = equity(acc, price)
    wins = [t for t in cl if t["pnl_usd"] > 0]
    gross_win = sum(t["pnl_usd"] for t in wins)
    gross_loss = -sum(t["pnl_usd"] for t in cl if t["pnl_usd"] <= 0)
    hist = [v for _, v in acc.get("equity_hist", [])] + [eq]
    peak, mdd = hist[0], 0.0
    for v in hist:
        peak = max(peak, v)
        mdd = min(mdd, (v / peak - 1) * 100)
    return {
        "equity": eq, "ret_pct": (eq / acc["start_usd"] - 1) * 100,
        "bh_pct": (price / acc["start_price"] - 1) * 100 if acc.get("start_price") else float("nan"),
        "n": len(cl), "wins": len(wins), "win_rate": len(wins) / len(cl) * 100 if cl else float("nan"),
        "profit_factor": gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else float("nan")),
        "max_dd": mdd, "days": (time.time() - acc.get("created", time.time())) / 86400,
    }
