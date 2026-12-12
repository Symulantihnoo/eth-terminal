"""Zakładka „Prosta”: wpisujesz, za ile kupiłeś(-aś) ETH – program (i bot) mówi, kiedy według planu sprzedać.

Dwa tryby planu (liczone raz, w chwili zapisu, żeby się nie „przesuwały”):
* KRÓTKO (dni–tygodnie, automatycznie):
  stop loss = zakup − 2 × typowy dzienny ruch (ATR dzienny), ograniczone do 4–15%;
  cele = zakup + 1 / 2 / 3 × ta odległość (+ opłaty), po 1/3 pozycji;
  stop ochronny po 1. celu = szczyt od zakupu − 1,5 × ATR dzienny; ostrzeżenie: trend 1h i 4h spadkowy.
* DŁUGO (miesiące, własne cele): do 3 cen docelowych i % pozycji do sprzedania przy każdej, własny stop loss (%),
  stop ochronny po 1. celu = szczyt − wybrany % (np. 15%); ostrzeżenie: trend dzienny (1D) spadkowy.
W obu trybach stop ochronny nigdy nie spada poniżej ceny zakupu z opłatami.
Dodatkowo „zbliża się cel / stop loss” – żeby zdążyć ustawić lub sprawdzić zlecenie na giełdzie.

To reguły planu, nie prognoza – nie porada inwestycyjna. Program niczego nie sprzedaje sam.
"""
from __future__ import annotations

import json
import time
from typing import Optional

import pandas as pd

from .data import DATA_DIR

HOLD_PATH = DATA_DIR / "simple_hold.json"

KIND = {"SL": "bad", "TRAIL": "bad", "WEAK": "warn", "HOLD": "info", "NOFX": "warn"}
ICON = {"SL": "🔴", "TRAIL": "🟠", "WEAK": "🟡", "HOLD": "⚪", "NOFX": "⚪"}


# ---------------------------------------------------------------------------
def load_hold(path=HOLD_PATH) -> Optional[dict]:
    try:
        h = json.loads(path.read_text(encoding="utf-8"))
        return h if h and float(h.get("buy", 0)) > 0 else None
    except Exception:  # noqa: BLE001
        return None


def save_hold(hold: dict, path=HOLD_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(hold, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def clear_hold(path=HOLD_PATH) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def make_hold(buy: float, ccy: str, amount_eth: float, atr_d_pct: float, fee_pct: float,
              bought_at: float | None = None, mode: str = "short", targets: list | None = None,
              fracs: list | None = None, sl_pct: float | None = None, trail_pct: float | None = None) -> dict:
    """Tworzy zapis zakupu z gotowym planem wyjścia (w walucie, w której podano cenę)."""
    fees = 2 * float(fee_pct)  # kupno + sprzedaż, w %
    if mode == "long":
        tg = sorted(float(t) for t in (targets or []) if t and float(t) > buy * (1 + fees / 100))[:3]
        if not tg:
            raise ValueError("Podaj co najmniej jeden cel wyższy niż cena zakupu (z opłatami).")
        fr = [max(0.0, float(f)) for f in (fracs or [1.0 / len(tg)] * len(tg))][:len(tg)]
        fr += [0.0] * (len(tg) - len(fr))
        fr[-1] = max(0.0, 1.0 - sum(fr[:-1]))  # ostatni cel = reszta
        slp = float(sl_pct if sl_pct is not None else 20.0)
        trp = float(trail_pct if trail_pct is not None else 15.0)
        weak, near = ["1D"], 0.03
    else:
        slp = min(15.0, max(4.0, 2.0 * float(atr_d_pct)))
        tg = [buy * (1 + (k * slp + fees) / 100) for k in (1, 2, 3)]
        fr = [1 / 3, 1 / 3, 1 / 3]
        trp = 1.5 * float(atr_d_pct)
        weak, near = ["1h", "4h"], 0.015
    return {
        "id": f"{int(time.time())}", "mode": mode, "buy": float(buy), "ccy": ccy, "amount_eth": float(amount_eth or 0),
        "bought_at": float(bought_at or time.time()), "saved_at": time.time(),
        "sl_pct": round(slp, 2), "fee_pct": float(fee_pct), "atr_d_pct": round(float(atr_d_pct), 2),
        "trail_pct": round(trp, 2), "weak_tfs": weak, "near_pct": near,
        "sl": buy * (1 - slp / 100), "tp": tg, "tp_frac": fr, "breakeven": buy * (1 + fees / 100),
    }


def to_ccy(price_usd: float, ccy: str, fx_rate: Optional[float]) -> Optional[float]:
    if ccy == "USD":
        return price_usd
    return price_usd * fx_rate if fx_rate else None


def peak_since(h1: Optional[pd.DataFrame], since_ts: float, price_usd: float) -> float:
    """Najwyższa cena (USD) od chwili zakupu – z świec 1h + bieżąca cena."""
    peak = float(price_usd)
    if h1 is not None and len(h1):
        since = pd.Timestamp(since_ts, unit="s", tz="UTC").floor("h")
        sub = h1.loc[h1.index >= since, "high"]
        if len(sub):
            peak = max(peak, float(sub.max()))
    return peak


def _fracs(hold: dict) -> list:
    return hold.get("tp_frac") or [1 / len(hold["tp"])] * len(hold["tp"])


def evaluate(hold: dict, price_usd: float, peak_usd: float, fx_rate: Optional[float],
             trend_scores: dict) -> dict:
    """Zwraca: stage (SL/TRAIL/TP1..TPn/WEAK/HOLD/NOFX), near (NEAR_TPi/NEAR_SL/None), wynik, aktualny stop."""
    ccy = hold.get("ccy", "USD")
    px = to_ccy(price_usd, ccy, fx_rate)
    pk = to_ccy(peak_usd, ccy, fx_rate)
    if px is None:
        return {"stage": "NOFX", "near": None, "price": None, "pnl_pct": None, "pnl_amt": None,
                "stop": hold["sl"], "trail": None, "tp_hit": 0, "peak": None}
    buy, sl, tp, be = hold["buy"], hold["sl"], hold["tp"], hold["breakeven"]
    pk = max(pk, px)
    fee = hold.get("fee_pct", 0)
    pnl_pct = (px / buy - 1) * 100 - 2 * fee
    amt = hold.get("amount_eth") or 0
    pnl_amt = (px - buy) * amt - (px + buy) * amt * fee / 100 if amt else None
    tp_hit = sum(1 for t in tp if pk >= t)  # ile celów osiągnięto (licząc szczyt od zakupu)
    trail_pct = hold.get("trail_pct") or 1.5 * hold.get("atr_d_pct", hold["sl_pct"] / 2)
    trail = max(be, pk * (1 - trail_pct / 100)) if tp_hit >= 1 else None
    stop = trail if trail is not None else sl
    down = all(trend_scores.get(tf, 0) <= -2 for tf in hold.get("weak_tfs", ["1h", "4h"]))

    stage = None
    if px <= sl and tp_hit == 0:
        stage = "SL"
    elif trail is not None and px <= trail:
        stage = "TRAIL"
    else:
        for i in range(len(tp) - 1, -1, -1):
            if px >= tp[i]:
                stage = f"TP{i + 1}"
                break
    if stage is None:
        stage = "WEAK" if (px > be and down) else "HOLD"

    near = None
    npct = hold.get("near_pct", 0.02)
    if stage in ("HOLD", "WEAK") or (stage.startswith("TP") and stage != f"TP{len(tp)}"):
        nxt = next((i for i, t in enumerate(tp) if px < t), None)
        if nxt is not None and px >= tp[nxt] * (1 - npct):
            near = f"NEAR_TP{nxt + 1}"
        elif tp_hit == 0 and px <= sl * (1 + npct):
            near = "NEAR_SL"
    return {"stage": stage, "near": near, "price": px, "peak": pk, "pnl_pct": pnl_pct, "pnl_amt": pnl_amt,
            "stop": stop, "trail": trail, "tp_hit": tp_hit}


def money(x: float, ccy: str, dec: int = 2) -> str:
    s = f"{x:,.{dec}f}".replace(",", " ")
    return f"{s} zł" if ccy == "PLN" else f"{s} $"


def _pct(f: float) -> str:
    return "1/3" if abs(f - 1 / 3) < 1e-6 else f"{f * 100:.0f}%"


def target_label(hold: dict, i: int) -> str:
    """Np. 'sprzedaj 1/3' / 'sprzedaj resztę'."""
    if i == len(hold["tp"]) - 1:
        return "sprzedaj resztę"
    return f"sprzedaj {_pct(_fracs(hold)[i])} pozycji"


def stage_kind(stage: str) -> str:
    return "ok" if stage.startswith("TP") else KIND.get(stage, "info")


def stage_title(hold: dict, stage: str) -> str:
    """Ikona + krótki tytuł etapu."""
    if stage.startswith("NEAR_TP"):
        i = int(stage[7:]) - 1
        return f"🔔 ZBLIŻA SIĘ {i + 1}. CEL ({money(hold['tp'][i], hold['ccy'])})"
    if stage == "NEAR_SL":
        return f"⚠️ CENA ZBLIŻA SIĘ DO STOP LOSSA ({money(hold['sl'], hold['ccy'])})"
    if stage.startswith("TP"):
        i = int(stage[2:]) - 1
        last = i == len(hold["tp"]) - 1
        return f"🟢 {target_label(hold, i).upper()} – osiągnięto {'ostatni' if last else f'{i + 1}.'} cel"
    return ICON.get(stage, "⚪") + " " + {
        "SL": "SPRZEDAJ – cena spadła do Twojego stop lossa",
        "TRAIL": "SPRZEDAJ RESZTĘ – zysk zaczął się kurczyć",
        "WEAK": "ROZWAŻ SPRZEDAŻ – jesteś na plusie, ale cena zaczyna spadać",
        "HOLD": "TRZYMAJ – nic nie rób",
        "NOFX": "BRAK KURSU ZŁOTÓWKI – nie mogę porównać ceny",
    }[stage]


def stage_text(hold: dict, stage: str) -> str:
    long_ = hold.get("mode") == "long"
    if stage.startswith("NEAR_TP"):
        i = int(stage[7:]) - 1
        return (f"Cena jest blisko {i + 1}. celu. Jeśli na giełdzie nie stoi jeszcze zlecenie sprzedaży „limit” "
                f"na {money(hold['tp'][i], hold['ccy'])} – ustaw je teraz ({target_label(hold, i)}).")
    if stage == "NEAR_SL":
        return ("Cena jest blisko stop lossa. Sprawdź, czy zlecenie stop loss na giełdzie jest ustawione. "
                "Nie przesuwaj go niżej „bo może odbije” – to najczęstszy błąd.")
    if stage.startswith("TP"):
        i = int(stage[2:]) - 1
        if i == len(hold["tp"]) - 1:
            return "Cena doszła do ostatniego celu. Plan każe sprzedać resztę i zrealizować zysk."
        return (f"Cena doszła do {i + 1}. celu. Plan: {target_label(hold, i)}. Resztę chroni stop ochronny – "
                "od teraz ta transakcja nie powinna skończyć się stratą. Przesuń stop loss na giełdzie wyżej.")
    return {
        "SL": "Cena spadła do poziomu, przy którym plan każe wyjść, żeby strata nie urosła. Sprzedaj wszystko. "
              "Nie czekaj na „odbicie” – to najczęstszy błąd początkujących.",
        "TRAIL": f"Cena była już wysoko (osiągnęła cel), ale spadła o ponad {hold.get('trail_pct', 0):.0f}% od szczytu. "
                 "Plan każe sprzedać resztę i zatrzymać zysk.",
        "WEAK": ("Jesteś na plusie, ale " + ("trend dzienny (wykres 1D) odwrócił się w dół. " if long_ else
                                             "krótki trend (1h i 4h) odwrócił się w dół. ")
                 + "Możesz sprzedać część, żeby nie oddać zysku. To nie jest twardy sygnał – decyzja należy do Ciebie."),
        "HOLD": "Cena nie doszła ani do stop lossa, ani do celu. Według planu – po prostu czekaj. "
                "Bot sam napisze, gdy coś trzeba zrobić.",
        "NOFX": "Cenę zakupu podano w złotówkach, a kurs USD/PLN jest teraz niedostępny.",
    }[stage]


def bot_events(hold: Optional[dict], ev: dict, state: dict, now: float | None = None) -> list[str]:
    """Decyduje, które etapy wysłać (każdy raz na zakup). Zwraca listę kodów etapów; aktualizuje state."""
    now = now or time.time()
    if hold is None:
        state.pop("simple", None)
        return []
    st = state.get("simple") or {}
    out: list[str] = []
    if st.get("id") != hold["id"]:
        st = {"id": hold["id"], "sent": [], "weak_at": 0}
        out.append("NEW")
    order = [f"TP{i + 1}" for i in range(len(hold["tp"]))]
    stage = ev["stage"]
    sent = set(st.get("sent", []))
    if (stage in ("SL", "TRAIL") or stage in order) and stage not in sent:
        out.append(stage)
        sent.add(stage)
        if stage in order:  # przeskok o kilka celów naraz – wysyłamy tylko najwyższy
            sent.update(order[:order.index(stage)])
            sent.update(f"NEAR_{c}" for c in order[:order.index(stage) + 1])
    elif stage == "WEAK" and now - st.get("weak_at", 0) > 12 * 3600:
        out.append("WEAK")
        st["weak_at"] = now
    near = ev.get("near")
    if near and near not in sent and near[5:] not in sent:
        out.append(near)
        sent.add(near)
    st["sent"] = sorted(sent)
    state["simple"] = st
    return out


def history_refs(frames: dict) -> dict:
    """Historyczne poziomy (USD) do ustawiania celów: szczyt 1 rok, 2 lata, rekord (z danych tygodniowych)."""
    out = {}
    try:
        d = frames["1D"].df
        last = d.index[-1]
        out["max_1y"] = float(d.loc[d.index >= last - pd.Timedelta(days=365), "high"].max())
        out["max_2y"] = float(d.loc[d.index >= last - pd.Timedelta(days=730), "high"].max())
    except Exception:  # noqa: BLE001
        pass
    try:
        w = frames["1W"].df
        i = w["high"].idxmax()
        out["ath"], out["ath_date"] = float(w.loc[i, "high"]), i
    except Exception:  # noqa: BLE001
        pass
    return out
