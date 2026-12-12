"""Kurs USD → PLN (przewalutowanie na złotówki).

Źródła:
* NA ŻYWO: Coinbase (api.coinbase.com/v2/exchange-rates) – kurs rynkowy, aktualizowany na bieżąco.
* KONTROLA / ZAPAS: NBP, tabela A (api.nbp.pl) – oficjalny kurs średni, publikowany w dni robocze ok. 12:00.

Zasady: kurs rynkowy jest porównywany z NBP – przy odchyleniu > 1,5% pokazujemy ostrzeżenie i używamy NBP.
Gdy żadne źródło nie odpowiada, używamy ostatniego zapisanego kursu z WYRAŹNYM oznaczeniem wieku;
jeśli i tego nie ma – kwot w PLN nie pokazujemy (nigdy nie zmyślamy kursu).
Uwaga: kwoty w PLN to przeliczenie poglądowe. Kantor / bank / giełda stosują własny kurs i marżę.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Optional

from .data import DATA_DIR, _get

FX_CACHE = DATA_DIR / "cache" / "fx_usdpln.json"
MAX_DEVIATION_PCT = 1.5


@dataclass
class FxRate:
    rate: Optional[float]              # USD -> PLN używany do przeliczeń
    source: str = ""
    fetched_at: float = 0.0            # kiedy pobrano
    live: Optional[float] = None       # kurs rynkowy (Coinbase)
    nbp: Optional[float] = None        # kurs NBP
    nbp_date: str = ""
    stale: bool = False
    warnings: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.rate is not None and self.rate > 0

    @property
    def age_s(self) -> float:
        return time.time() - self.fetched_at if self.fetched_at else float("inf")


def fetch_live() -> float:
    d = _get("coinbase_fx", "https://api.coinbase.com/v2/exchange-rates", {"currency": "USD"})
    return float(d["data"]["rates"]["PLN"])


def fetch_nbp() -> tuple[float, str]:
    d = _get("nbp", "https://api.nbp.pl/api/exchangerates/rates/a/usd/", {"format": "json"})
    r = d["rates"][-1]
    return float(r["mid"]), str(r["effectiveDate"])


def choose(live: Optional[float], nbp: Optional[float], nbp_date: str = "") -> FxRate:
    """Logika wyboru kursu (bez sieci – łatwa do testowania)."""
    valid = lambda x: x is not None and 1.0 < x < 20.0  # noqa: E731 – sanity check dla USD/PLN
    live = live if valid(live) else None
    nbp = nbp if valid(nbp) else None
    now = time.time()
    if live and nbp:
        dev = abs(live - nbp) / nbp * 100
        if dev > MAX_DEVIATION_PCT:
            return FxRate(nbp, f"NBP (tabela A, {nbp_date})", now, live, nbp, nbp_date,
                          warnings=[f"Kurs rynkowy {live:.4f} odbiega od NBP o {dev:.1f}% – użyto kursu NBP"])
        return FxRate(live, "Coinbase (kurs rynkowy)", now, live, nbp, nbp_date)
    if live:
        return FxRate(live, "Coinbase (kurs rynkowy)", now, live, None, "",
                      warnings=["Brak kontroli z NBP"])
    if nbp:
        return FxRate(nbp, f"NBP (tabela A, {nbp_date})", now, None, nbp, nbp_date,
                      warnings=["Kurs rynkowy niedostępny – użyto oficjalnego kursu NBP (aktualizowany raz dziennie)"])
    return FxRate(None, "", 0.0, warnings=["Brak kursu USD/PLN"])


_mem: dict = {}


def get_usd_pln(live_ttl: int = 60, nbp_ttl: int = 3600) -> FxRate:
    """Pobiera kurs z pamięcią podręczną (rynkowy co 60 s, NBP co 1 h), z zapasem na dysku."""
    now = time.time()
    live = _mem.get("live")
    if not live or now - live[1] > live_ttl:
        try:
            _mem["live"] = (fetch_live(), now)
        except Exception:  # noqa: BLE001
            pass
    nbp = _mem.get("nbp")
    if not nbp or now - nbp[2] > nbp_ttl:
        try:
            r, d = fetch_nbp()
            _mem["nbp"] = (r, d, now)
        except Exception:  # noqa: BLE001
            pass
    lv = _mem.get("live")
    nb = _mem.get("nbp")
    fx = choose(lv[0] if lv and now - lv[1] < 600 else None, nb[0] if nb else None, nb[1] if nb else "")
    if fx.ok:
        if lv and fx.live:
            fx.fetched_at = lv[1]
        try:
            FX_CACHE.parent.mkdir(parents=True, exist_ok=True)
            FX_CACHE.write_text(json.dumps({"rate": fx.rate, "source": fx.source, "fetched_at": fx.fetched_at,
                                            "nbp": fx.nbp, "nbp_date": fx.nbp_date}), encoding="utf-8")
        except OSError:
            pass
        return fx
    try:  # ostatni zapisany kurs – wyraźnie oznaczony
        c = json.loads(FX_CACHE.read_text(encoding="utf-8"))
        age_h = (now - c["fetched_at"]) / 3600
        return FxRate(c["rate"], c["source"] + " – zapisany", c["fetched_at"], None, c.get("nbp"), c.get("nbp_date", ""),
                      stale=True, warnings=[f"Źródła kursu niedostępne – użyto kursu sprzed {age_h:.1f} h"])
    except Exception:  # noqa: BLE001
        return fx


def pln(x_usd: float, fx: Optional[FxRate], dec: int = 0) -> str:
    """'≈ 7 194 zł' albo '' gdy brak kursu."""
    if fx is None or not fx.ok or x_usd is None or x_usd != x_usd:
        return ""
    return f"≈ {x_usd * fx.rate:,.{dec}f} zł".replace(",", " ")


def usd_pln(x_usd: float, fx: Optional[FxRate], dec: int = 0) -> str:
    """'1 790 $ (≈ 7 194 zł)'."""
    base = f"{x_usd:,.{dec}f} $".replace(",", " ")
    p = pln(x_usd, fx, dec)
    return f"{base} ({p})" if p else base
