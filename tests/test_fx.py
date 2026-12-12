"""Testy przewalutowania USD -> PLN (bez sieci)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth import fx  # noqa: E402


def test_live_used_when_close_to_nbp():
    r = fx.choose(4.02, 4.017, "2026-11-18")
    assert r.ok and r.rate == 4.02 and "Coinbase" in r.source and not r.warnings


def test_nbp_used_when_live_deviates():
    r = fx.choose(3.76, 4.017, "2026-11-18")  # np. odstające kwotowanie
    assert r.rate == 4.017 and "NBP" in r.source and r.warnings


def test_fallbacks_and_no_fabrication():
    assert fx.choose(None, 4.0, "d").rate == 4.0
    assert fx.choose(4.0, None).rate == 4.0
    none = fx.choose(None, None)
    assert not none.ok and fx.pln(100, none) == ""
    assert not fx.choose(0.0, 99.0).ok  # wartości bez sensu odrzucone


def test_formatting():
    r = fx.choose(4.0, 4.0, "d")
    assert fx.pln(1790.5, r, 2) == "≈ 7 162.00 zł"
    assert fx.usd_pln(1000, r) == "1 000 $ (≈ 4 000 zł)"
    assert fx.usd_pln(1000, None) == "1 000 $"
