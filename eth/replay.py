"""Analiza wsteczna „Nie dla psa dla pana to” – kiedy bot by wszedł w ostatnich N dniach i co by z tego wyszło.

SYMULACJA historyczna, nie realne wyniki i nie porada inwestycyjna.

Jak liczone (bez zaglądania w przyszłość):
* Dla każdej zamkniętej świecy 1h z ostatnich N dni odtwarzamy ocenę asystenta (ten sam kod co bot:
  engine.assistant_eval + risk.assess) wyłącznie z danych znanych na koniec tej godziny.
* Świece 4h i dzienne: tylko zamknięte do tej chwili (bot na żywo widzi też bieżącą, niedomkniętą świecę).
* Model prognoz 24h: uczony raz na dobę wyłącznie na danych sprzed danej doby (z odstępem na etykiety),
  waga modelu dobierana tak jak na żywo (walidacja out-of-sample). Bot na żywo przelicza go częściej.
* „Wejście” = moment, gdy ocena zmienia się na 🟢 (tak jak sygnał wejścia bota), kupno po cenie otwarcia
  następnej godziny. Wyjście wg planu z zakładki „Prosta” (stop loss / 3 cele / stop ochronny) – na cenach
  zamknięć godzinowych, z prowizją i poślizgiem – ten sam silnik co „Ćwiczenia na niby”.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from . import data as dt
from . import dip
from . import engine as eng
from . import forecast as fc
from . import indicators as ind
from . import paper as pp
from . import risk as rk

H = 24  # horyzont modelu użytego przez asystenta (24h)


def _daily_model_probs(h1raw: pd.DataFrame, start: pd.Timestamp, thr: float) -> pd.DataFrame:
    """Prawdopodobieństwa modelu 24h [spadek, konsolidacja, wzrost] dla każdej godziny od `start`.
    Model uczony raz na dobę tylko na danych sprzed tej doby (purge H świec)."""
    df = h1raw[h1raw["closed"]].drop(columns="closed")
    X = fc.build_features(df)
    y = fc.make_labels(df["close"], H, thr)
    valid = X.notna().all(axis=1)
    out = []
    for day0 in pd.date_range(start.floor("D"), df.index[-1], freq="D"):
        day1 = day0 + pd.Timedelta(days=1)
        # etykieta świecy t znana dopiero po t+H -> do uczenia tylko świece z t + H <= początek doby
        lab = valid & y.notna() & (X.index + pd.Timedelta(hours=H) <= day0)
        X_lab, y_lab = X[lab], y[lab]
        rows = X[valid & (X.index >= day0) & (X.index < day1)]
        if rows.empty or len(X_lab) < fc.MIN_TRAIN + 100:
            continue
        oos = fc.walk_forward(X_lab, y_lab, H)
        w = 0.0
        if len(oos) >= 100:
            pm, pb, yy = oos[["m0", "m1", "m2"]].values, oos[["b0", "b1", "b2"]].values, oos["y"].values
            half = len(oos) // 2
            grid = np.linspace(0, 1, 21)
            w = float(grid[np.argmin([fc.brier(g * pm[:half] + (1 - g) * pb[:half], yy[:half]) for g in grid])])
        pm = fc._fit_predict(X_lab.values, y_lab.values, rows.values)
        base = fc._base_probs(y_lab.values)
        p = w * pm + (1 - w) * base
        p = p / p.sum(axis=1, keepdims=True)
        out.append(pd.DataFrame(p, index=rows.index, columns=["p0", "p1", "p2"]))
    return pd.concat(out) if out else pd.DataFrame(columns=["p0", "p1", "p2"])


def _closed_upto(df: pd.DataFrame, t_end: pd.Timestamp, tf_hours: int) -> pd.DataFrame:
    """Świece interwału tf zamknięte do chwili t_end (indeks = początek świecy)."""
    return df[df.index + pd.Timedelta(hours=tf_hours) <= t_end]


def replay(settings: dict, days: int = 10, frames: dict | None = None) -> dict:
    """Zwraca oś czasu ocen, listę wejść z wynikami i podsumowanie konta ćwiczeniowego."""
    if frames is None:
        frames = {"1h": dt.get_ohlcv("ETH/USD", "1h", history=3000).df,
                  "4h": dt.get_ohlcv("ETH/USD", "4h").df,
                  "1D": dt.get_ohlcv("ETH/USD", "1D").df}
    h1raw = frames["1h"]
    h1c = h1raw[h1raw["closed"]]
    h1i = ind.add_all(h1c.drop(columns="closed"))
    r4 = frames["4h"][frames["4h"]["closed"]]
    rD = frames["1D"][frames["1D"]["closed"]]
    d4i = ind.add_all(r4.drop(columns="closed"))
    dDi = ind.add_all(rD.drop(columns="closed"), periods_per_year=365)

    end = h1c.index[-1]
    start = end - pd.Timedelta(days=days) + pd.Timedelta(hours=1)
    probs = _daily_model_probs(h1raw, start, settings["thr_24h"])
    costs = rk.Costs(fee_pct=settings["fee_pct"], spread_bp=2.0, slippage_bp=settings["slip_bp"])
    atr_hist = h1i["atr_pct"]

    rows = []
    for t in h1i.index[h1i.index >= start]:
        t_end = t + pd.Timedelta(hours=1)  # ocena na zamknięciu świecy t
        h1t = h1i.loc[:t]
        last = h1t.iloc[-1]
        d4t, dDt = _closed_upto(d4i, t_end, 4), _closed_upto(dDi, t_end, 24)
        if len(d4t) < 60 or len(dDt) < 60:
            continue
        price = float(last["close"])
        trend_scores = {}
        for tf, d in (("1h", h1t), ("4h", d4t), ("1D", dDt)):
            trend_scores[tf] = ind.trend_label(d.iloc[-1])[1]
        levels = ind.support_resistance(_closed_upto(r4, t_end, 4).drop(columns="closed"))
        aps = atr_hist.loc[:t].dropna().tail(500)
        atr_pctile = float((aps < aps.iloc[-1]).mean()) if len(aps) else 0.5
        p = probs.loc[t].values if t in probs.index else None
        f24 = fc.ForecastResult("24h", settings["thr_24h"], p is not None, probs=p)
        atr_now = float(last["atr"])
        sc_l = rk.trade_scenario("LONG", price, atr_now, levels, costs, 1.0, last["ema20"], last["ema50"])
        sc_s = rk.trade_scenario("SHORT", price, atr_now, levels, costs, 1.0, last["ema20"], last["ema50"])
        risk = rk.assess({"trend_scores": trend_scores, "atr_pct_pctile": atr_pctile, "rsi": float(last["rsi"]),
                          "macd_hist": float(last["hist"]), "probs": p, "rr_long": sc_l["rr_do_poziomu"],
                          "rr_short": sc_s["rr_do_poziomu"], "spread_bp": 2.0, "depth_usd": 2e6, "data_ok": True})
        fr = {"1h": NS(df=h1c.loc[:t].tail(200))}
        a = eng.assistant_eval(price, fr, last, levels, trend_scores, {"24h": f24}, risk, atr_pctile, True,
                               pre={"4h": d4t, "1D": dDt})
        rows.append({"t": t_end, "price": price, "code": a["code"], "overall": a["overall"], "n_ok": a["n_ok"],
                     "n_conds": len(a["conds"]), "atr_d_pct": a["atr_d_pct"], "trend_1D": trend_scores["1D"],
                     "missing": [c[1] for c in a["conds"] if not c[0]]})
    tl = pd.DataFrame(rows).set_index("t") if rows else pd.DataFrame()
    return {"timeline": tl, **_outcomes(tl, h1c, settings), "start": start, "end": end + pd.Timedelta(hours=1),
            "days": days, "dip": dip_report(h1c, h1i, dDi, settings, start)}


def dip_report(h1c: pd.DataFrame, h1i: pd.DataFrame, dDi: pd.DataFrame, settings: dict,
               start: pd.Timestamp) -> dict:
    """🎣 Łowca dołków: ten sam okres co analiza + najdłuższa dostępna historia (ok. 4 miesiące)."""
    tl = dip.timeline(h1i, dDi, start)
    long_start = h1i.index[0] + pd.Timedelta(days=8)  # 7 dni na szczyt + zapas na wskaźniki
    tl_long = dip.timeline(h1i, dDi, long_start)
    return {"window": {"timeline": tl, **_outcomes(tl, h1c, settings)},
            "long": {"timeline": tl_long, **_outcomes(tl_long, h1c, settings),
                     "days": (h1i.index[-1] - long_start).days}}


def _outcomes(tl: pd.DataFrame, h1c: pd.DataFrame, settings: dict) -> dict:
    """Wejścia (zmiana oceny na 🟢), co rynek zrobił potem i wynik konta ćwiczeniowego."""
    if tl.empty:
        return {"entries": pd.DataFrame(), "account": None, "bh_pct": np.nan}
    prev = tl["code"].shift(1).fillna("")
    sig_times = list(tl.index[(tl["code"] == "BUY") & (prev != "BUY")])
    opens = h1c["open"]
    closes = h1c["close"]
    entries = []
    for ts in sig_times:  # ts = koniec świecy -> wejście po otwarciu następnej (indeks ts)
        if ts not in opens.index:
            entries.append({"sygnał": ts, "wejście": np.nan})
            continue
        px = float(opens.loc[ts])
        fut = h1c.loc[ts:]
        after24 = fut["close"].iloc[min(23, len(fut) - 1)] if len(fut) else np.nan
        w48 = fut.iloc[:48]
        entries.append({"sygnał": ts, "wejście": px,
                        "po_24h_%": (after24 / px - 1) * 100 if len(fut) >= 24 else np.nan,
                        "max_wzrost_48h_%": (w48["high"].max() / px - 1) * 100,
                        "max_spadek_48h_%": (w48["low"].min() / px - 1) * 100,
                        "do_teraz_%": (float(closes.iloc[-1]) / px - 1) * 100})
    ent = pd.DataFrame(entries)

    # Konto ćwiczeniowe: te same zasady co „Ćwiczenia na niby”
    start_usd = float(settings.get("capital_usd") or settings.get("capital") or 1000)
    first_t = tl.index[0]
    acc = pp.new_account(start_usd, float(opens.loc[first_t]) if first_t in opens.index else tl["price"].iloc[0],
                         now=first_t.timestamp())
    sig = set(sig_times)
    peak = None
    for ts, row in h1c.loc[first_t:].iterrows():
        now = (ts + pd.Timedelta(hours=1)).timestamp()
        if acc["open"] is None and ts in sig:
            atr_d = float(tl.loc[ts, "atr_d_pct"]) if ts in tl.index else 3.0
            pp.open_trade(acc, float(row["open"]), atr_d, settings["risk_pct"], settings["fee_pct"],
                          settings["slip_bp"], now=ts.timestamp())
            peak = float(row["open"])
        if acc["open"] is not None:
            peak = max(peak or row["close"], float(row["close"]))
            t1d = int(tl["trend_1D"].asof(ts + pd.Timedelta(hours=1))) if len(tl) else 0
            pp.step(acc, float(row["close"]), peak, {"1h": 0, "4h": 0, "1D": t1d}, settings["fee_pct"],
                    settings["slip_bp"], now=now)
    last_px = float(closes.iloc[-1])
    st = pp.stats(acc, last_px)
    st["ret_pct"] = (pp.equity(acc, last_px) / start_usd - 1) * 100
    bh = (last_px / float(opens.loc[first_t]) - 1) * 100 if first_t in opens.index else np.nan
    return {"entries": ent, "account": acc, "acc_stats": st, "bh_pct": bh}


def closest(tl: pd.DataFrame) -> dict:
    """Moment najbliższy wejścia (najwyższa ocena ogólna)."""
    t = tl["overall"].idxmax()
    row = tl.loc[t]
    return {"t": t, "overall": float(row["overall"]), "price": float(row["price"]), "missing": list(row["missing"])}


def summary_text(r: dict) -> str:
    """Krótki tekst do Telegrama (HTML)."""
    tl, ent = r["timeline"], r["entries"]
    if tl.empty:
        return "Za mało danych do analizy wstecznej."
    cnt = tl["code"].value_counts()
    lines = [f"🐕 <b>Nie dla psa dla pana to</b> – analiza wsteczna {r['days']} dni "
             f"({r['start']:%d.%m}–{r['end']:%d.%m}, UTC)",
             f"Godziny: 🟢 {cnt.get('BUY', 0)} · 🟡 {cnt.get('WATCH', 0)} · 🔴 {cnt.get('NO', 0)}"]
    if ent.empty:
        lines.append("\nBot <b>ani razu by nie wszedł</b> – warunki kupna nie były spełnione.")
        b = closest(tl)
        lines.append(f"Najbliżej było {b['t']:%d.%m %H:%M} (ocena {b['overall']:.0f}% przy progu 70%, cena "
                     f"{b['price']:,.0f} $). Brakowało: {'; '.join(b['missing']) or '—'}.".replace(",", " "))
    else:
        lines.append(f"\nBot <b>wszedłby {len(ent)}×</b>:")
        for _, e in ent.iterrows():
            p24 = "brak (za wcześnie)" if pd.isna(e.get("po_24h_%")) else f"{e['po_24h_%']:+.1f}%"
            lines.append(f"• {e['sygnał']:%d.%m %H:%M} po {e['wejście']:,.0f} $ → po 24h {p24}, "
                         f"maks. ▲{e['max_wzrost_48h_%']:+.1f}% / ▼{e['max_spadek_48h_%']:+.1f}% w 48h".replace(",", " "))
    st = r.get("acc_stats") or {}
    if st:
        lines.append(f"\nKonto na niby wg planu bota: <b>{st['ret_pct']:+.2f}%</b> "
                     f"(transakcje zamknięte: {st['n']}) · kup i trzymaj: {r['bh_pct']:+.2f}%")
    d = r.get("dip")
    if d:
        w, lg = d["window"], d["long"]
        lines.append(f"\n🎣 <b>Łowca dołków</b> (tryb ryzykowny): w tym okresie {len(w['entries'])} sygnałów, konto "
                     f"{w['acc_stats']['ret_pct']:+.2f}%. Na {lg['days']} dniach: {len(lg['entries'])} sygnałów, "
                     f"konto {lg['acc_stats']['ret_pct']:+.2f}% (zamknięte {lg['acc_stats']['n']}, na plus "
                     f"{lg['acc_stats']['wins']}) · kup i trzymaj {lg['bh_pct']:+.2f}%.")
    lines.append("\n<i>Symulacja na danych historycznych – nie realny wynik i nie porada inwestycyjna. "
                 "10 dni to bardzo mało, żeby ocenić strategię.</i>")
    return "\n".join(lines)
