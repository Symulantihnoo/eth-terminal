"""Warstwa danych: publiczne API Kraken (główne) i Coinbase Exchange (zapasowe / dłuższa historia).

Zasady:
* Żadnych kluczy API – wyłącznie publiczne endpointy tylko do odczytu.
* Nigdy nie generujemy cen. Jeśli pobranie się nie uda, zwracamy ostatnie poprawnie pobrane
  dane z pamięci podręcznej na dysku z wyraźną flagą ``stale=True`` albo błąd.
* Ograniczanie częstotliwości zapytań (throttle) per host, aby nie przekraczać limitów API.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CACHE_DIR = DATA_DIR / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = "eth-intelligence-terminal/1.0 (local, read-only)"
TIMEOUT = 12

# Interwały: nazwa -> minuty
TIMEFRAMES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1D": 1440, "1W": 10080}

KRAKEN_PAIRS = {"ETH/USD": "ETHUSD", "ETH/USDT": "ETHUSDT", "BTC/USD": "XBTUSD", "BTC/USDT": "XBTUSDT"}
COINBASE_PRODUCTS = {"ETH/USD": "ETH-USD", "ETH/USDT": "ETH-USDT", "BTC/USD": "BTC-USD", "BTC/USDT": "BTC-USDT"}
COINBASE_GRAN = {"5m": 300, "15m": 900, "1h": 3600, "1D": 86400}  # 4h i 1W budujemy przez resampling


# ---------------------------------------------------------------------------
# Throttling
# ---------------------------------------------------------------------------
class _Throttle:
    """Minimalny odstęp między zapytaniami do danego hosta (bezpieczny wątkowo)."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._last + self.min_interval - now
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()


_THROTTLES = {
    "kraken": _Throttle(1.1),     # Kraken: licznik ~1 zapytanie/s dla publicznych endpointów
    "coinbase": _Throttle(0.25),  # Coinbase Exchange: do 10 zapytań/s publicznie
    "coinbase_fx": _Throttle(1.0),  # Coinbase – kursy walut
    "nbp": _Throttle(1.0),          # Narodowy Bank Polski – kursy oficjalne
}


class DataError(RuntimeError):
    pass


def _get(host_key: str, url: str, params: Optional[dict] = None, retries: int = 2):
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        _THROTTLES[host_key].wait()
        try:
            r = requests.get(url, params=params, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
            if r.status_code == 429:
                time.sleep(2.0 * (attempt + 1))
                last_exc = DataError(f"{host_key}: limit zapytań (HTTP 429)")
                continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
            time.sleep(0.8 * (attempt + 1))
    raise DataError(f"{host_key}: nie udało się pobrać danych ({last_exc})")


# ---------------------------------------------------------------------------
# Wynik pobrania
# ---------------------------------------------------------------------------
@dataclass
class Fetched:
    df: pd.DataFrame
    source: str
    fetched_at: float  # epoch s – kiedy dane zostały faktycznie pobrane z API
    stale: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def age_s(self) -> float:
        return time.time() - self.fetched_at


# ---------------------------------------------------------------------------
# Walidacja świec
# ---------------------------------------------------------------------------
def validate_ohlcv(df: pd.DataFrame, tf_minutes: int) -> list[str]:
    """Zwraca listę problemów z jakością danych (pusta = OK)."""
    issues: list[str] = []
    if df is None or df.empty:
        return ["brak świec"]
    cols = ["open", "high", "low", "close", "volume"]
    if df[cols].isna().any().any():
        issues.append("puste wartości w świecach")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        issues.append("niedodatnie ceny")
    bad_hl = (df["high"] < df[["open", "close"]].max(axis=1) - 1e-9) | (df["low"] > df[["open", "close"]].min(axis=1) + 1e-9)
    if bad_hl.any():
        issues.append(f"niespójne high/low w {int(bad_hl.sum())} świecach")
    if not df.index.is_monotonic_increasing or df.index.has_duplicates:
        issues.append("niemonotoniczne lub zduplikowane znaczniki czasu")
    if len(df) > 2:
        step = pd.Timedelta(minutes=tf_minutes)
        diffs = df.index.to_series().diff().dropna()
        gaps = (diffs > step * 1.5).sum()
        if tf_minutes < 10080 and gaps / len(df) > 0.05:
            issues.append(f"luki w danych: {int(gaps)} przerw")
    return issues


def is_stale(df: pd.DataFrame, tf_minutes: int, now: Optional[pd.Timestamp] = None) -> bool:
    """Ostatnia świeca starsza niż 2 interwały (min. 15 min) => dane nieaktualne."""
    if df is None or df.empty:
        return True
    now = now or pd.Timestamp.now(tz="UTC")
    tolerance = pd.Timedelta(minutes=max(2 * tf_minutes, 15))
    return (now - df.index[-1]) > tolerance + pd.Timedelta(minutes=tf_minutes)


# ---------------------------------------------------------------------------
# Kraken
# ---------------------------------------------------------------------------
def _kraken_result(payload: dict) -> dict:
    if payload.get("error"):
        raise DataError("Kraken: " + "; ".join(payload["error"]))
    return payload["result"]


def kraken_ohlc(symbol: str, tf: str) -> pd.DataFrame:
    pair = KRAKEN_PAIRS[symbol]
    res = _kraken_result(_get("kraken", "https://api.kraken.com/0/public/OHLC",
                              {"pair": pair, "interval": TIMEFRAMES[tf]}))
    key = next(k for k in res if k != "last")
    rows = res[key]
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "vwap", "volume", "count"])
    df["time"] = pd.to_datetime(df["time"].astype(int), unit="s", utc=True)
    for c in ["open", "high", "low", "close", "vwap", "volume"]:
        df[c] = df[c].astype(float)
    df = df.set_index("time").sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return _mark_closed(df[["open", "high", "low", "close", "volume"]], TIMEFRAMES[tf])


def kraken_ticker(symbols: list[str]) -> dict:
    pairs = ",".join(KRAKEN_PAIRS[s] for s in symbols)
    res = _kraken_result(_get("kraken", "https://api.kraken.com/0/public/Ticker", {"pair": pairs}))
    out = {}
    # Kraken zwraca klucze w swoim formacie – dopasowujemy po kolejności/alt
    alt_map = {"ETHUSD": "XETHZUSD", "XBTUSD": "XXBTZUSD", "ETHUSDT": "ETHUSDT", "XBTUSDT": "XBTUSDT"}
    for s in symbols:
        p = KRAKEN_PAIRS[s]
        t = res.get(alt_map.get(p, p)) or res.get(p)
        if t is None:
            continue
        out[s] = {
            "last": float(t["c"][0]),
            "bid": float(t["b"][0]),
            "ask": float(t["a"][0]),
            "volume_24h": float(t["v"][1]),
            "vwap_24h": float(t["p"][1]),
            "high_24h": float(t["h"][1]),
            "low_24h": float(t["l"][1]),
            "open_today": float(t["o"]),
        }
    return out


def kraken_depth(symbol: str, count: int = 100) -> dict:
    pair = KRAKEN_PAIRS[symbol]
    res = _kraken_result(_get("kraken", "https://api.kraken.com/0/public/Depth", {"pair": pair, "count": count}))
    book = next(iter(res.values()))
    bids = np.array([[float(p), float(v)] for p, v, *_ in book["bids"]])
    asks = np.array([[float(p), float(v)] for p, v, *_ in book["asks"]])
    return liquidity_stats(bids, asks)


def liquidity_stats(bids: np.ndarray, asks: np.ndarray) -> dict:
    best_bid, best_ask = bids[0, 0], asks[0, 0]
    mid = (best_bid + best_ask) / 2
    spread_bp = (best_ask - best_bid) / mid * 1e4
    out = {"best_bid": best_bid, "best_ask": best_ask, "mid": mid, "spread_bp": spread_bp}
    for pct in (0.5, 1.0):
        lo, hi = mid * (1 - pct / 100), mid * (1 + pct / 100)
        out[f"bid_depth_usd_{pct}"] = float((bids[bids[:, 0] >= lo, 0] * bids[bids[:, 0] >= lo, 1]).sum())
        out[f"ask_depth_usd_{pct}"] = float((asks[asks[:, 0] <= hi, 0] * asks[asks[:, 0] <= hi, 1]).sum())
    tot = out["bid_depth_usd_1.0"] + out["ask_depth_usd_1.0"]
    out["imbalance"] = (out["bid_depth_usd_1.0"] - out["ask_depth_usd_1.0"]) / tot if tot else 0.0
    return out


def estimate_slippage_bp(bids: np.ndarray, asks: np.ndarray, notional_usd: float, side: str) -> float:
    """Szacunkowy poślizg (bp względem mid) przy zjedzeniu książki zleceń za kwotę notional."""
    levels = asks if side == "buy" else bids
    mid = (bids[0, 0] + asks[0, 0]) / 2
    remaining, cost, qty = notional_usd, 0.0, 0.0
    for price, vol in levels:
        take = min(remaining, price * vol)
        cost += take
        qty += take / price
        remaining -= take
        if remaining <= 1e-9:
            break
    if remaining > 1e-9 or qty == 0:
        return float("nan")
    avg = cost / qty
    return abs(avg - mid) / mid * 1e4


# ---------------------------------------------------------------------------
# Coinbase Exchange
# ---------------------------------------------------------------------------
def coinbase_candles(symbol: str, tf: str, n_candles: int = 300) -> pd.DataFrame:
    """Pobiera świece z Coinbase (stronicowanie po 300). 4h i 1W przez resampling z 1h/1D."""
    base_tf = {"4h": "1h", "1W": "1D"}.get(tf, tf)
    gran = COINBASE_GRAN[base_tf]
    mult = {"4h": 4, "1W": 7}.get(tf, 1)
    need = n_candles * mult
    product = COINBASE_PRODUCTS[symbol]
    frames = []
    end = pd.Timestamp.now(tz="UTC")
    while need > 0:
        batch = min(300, need)
        start = end - pd.Timedelta(seconds=gran * batch)
        rows = _get("coinbase", f"https://api.exchange.coinbase.com/products/{product}/candles",
                    {"granularity": gran, "start": start.isoformat(), "end": end.isoformat()})
        if not rows:
            break
        frames.append(pd.DataFrame(rows, columns=["time", "low", "high", "open", "close", "volume"]))
        need -= batch
        end = start
    if not frames:
        raise DataError("Coinbase: brak świec")
    df = pd.concat(frames)
    df["time"] = pd.to_datetime(df["time"].astype(int), unit="s", utc=True)
    df = df.set_index("time").sort_index()
    df = df[~df.index.duplicated(keep="last")][["open", "high", "low", "close", "volume"]].astype(float)
    if tf in ("4h", "1W"):
        df = resample_ohlcv(df, "4h" if tf == "4h" else "W-MON")
    return _mark_closed(df, TIMEFRAMES[tf])


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    kw = {"label": "left", "closed": "left"}
    out = df.resample(rule, **kw).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return out.dropna()


def coinbase_ticker(symbol: str) -> dict:
    t = _get("coinbase", f"https://api.exchange.coinbase.com/products/{COINBASE_PRODUCTS[symbol]}/ticker")
    return {"last": float(t["price"]), "bid": float(t["bid"]), "ask": float(t["ask"]), "volume_24h": float(t["volume"])}


# ---------------------------------------------------------------------------
# Pomocnicze
# ---------------------------------------------------------------------------
def _mark_closed(df: pd.DataFrame, tf_minutes: int, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """Dodaje kolumnę ``closed`` – czy świeca jest zamknięta (ważne, by nie używać niezamkniętej w modelu)."""
    now = now or pd.Timestamp.now(tz="UTC")
    df = df.copy()
    df["closed"] = (df.index + pd.Timedelta(minutes=tf_minutes)) <= now
    return df


def _cache_path(name: str) -> Path:
    return CACHE_DIR / f"{name.replace('/', '_')}.pkl"


def _save_cache(name: str, fetched: Fetched) -> None:
    try:
        pd.to_pickle({"df": fetched.df, "source": fetched.source, "fetched_at": fetched.fetched_at}, _cache_path(name))
    except Exception:
        pass


def _load_cache(name: str) -> Optional[Fetched]:
    p = _cache_path(name)
    if not p.exists():
        return None
    try:
        d = pd.read_pickle(p)
        return Fetched(d["df"], d["source"], d["fetched_at"], stale=True,
                       warnings=["Użyto danych z pamięci podręcznej – API niedostępne"])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Publiczne API modułu
# ---------------------------------------------------------------------------
def get_ohlcv(symbol: str, tf: str, prefer: str = "kraken", history: int = 0) -> Fetched:
    """Świece OHLCV z fallbackiem Kraken -> Coinbase -> cache dyskowy (oznaczony jako nieaktualny).

    history>0 wymusza dłuższą historię z Coinbase (stronicowanie), np. do trenowania modeli.
    """
    name = f"ohlcv_{symbol}_{tf}_{'hist' if history else 'live'}"
    errors = []
    order = ["coinbase", "kraken"] if (prefer == "coinbase" or history) else ["kraken", "coinbase"]
    if symbol.endswith("USDT") and history:
        order = ["kraken", "coinbase"]
    for src in order:
        try:
            if src == "kraken":
                df = kraken_ohlc(symbol, tf)
                source = f"Kraken ({KRAKEN_PAIRS[symbol]}, {tf})"
            else:
                df = coinbase_candles(symbol, tf, n_candles=history or 300)
                source = f"Coinbase Exchange ({COINBASE_PRODUCTS[symbol]}, {tf})"
            warn = validate_ohlcv(df, TIMEFRAMES[tf])
            stale = is_stale(df, TIMEFRAMES[tf])
            if stale:
                warn.append("ostatnia świeca jest nieaktualna")
            f = Fetched(df, source, time.time(), stale=stale, warnings=warn)
            if not warn:
                _save_cache(name, f)
            return f
        except Exception as exc:  # noqa: BLE001 – przechodzimy do następnego źródła
            errors.append(f"{src}: {exc}")
    cached = _load_cache(name)
    if cached is not None:
        cached.warnings += errors
        return cached
    raise DataError(" | ".join(errors))


def get_tickers() -> Fetched:
    """Ceny bieżące ETH/USD, ETH/USDT, BTC/USD (+ kontrola krzyżowa z Coinbase)."""
    symbols = ["ETH/USD", "ETH/USDT", "BTC/USD"]
    warnings: list[str] = []
    try:
        data = kraken_ticker(symbols)
        source = "Kraken"
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Kraken: {exc}")
        data, source = {}, "Coinbase Exchange"
        for s in symbols:
            try:
                data[s] = coinbase_ticker(s)
            except Exception as exc2:  # noqa: BLE001
                warnings.append(f"Coinbase {s}: {exc2}")
    if not data:
        cached = _load_cache("tickers")
        if cached:
            cached.warnings += warnings
            return cached
        raise DataError(" | ".join(warnings))
    # kontrola krzyżowa – wykrywa błędne/odstające kwotowania
    if source == "Kraken":
        try:
            cb = coinbase_ticker("ETH/USD")["last"]
            kr = data["ETH/USD"]["last"]
            dev = abs(cb - kr) / kr * 100
            data["_crosscheck"] = {"coinbase_eth_usd": cb, "deviation_pct": dev}
            if dev > 1.0:
                warnings.append(f"Rozbieżność cen Kraken vs Coinbase: {dev:.2f}%")
        except Exception:  # noqa: BLE001
            pass
    df = pd.DataFrame(data).T if data else pd.DataFrame()
    f = Fetched(df, source, time.time(), stale=False, warnings=warnings)
    f.raw = data  # type: ignore[attr-defined]
    _save_cache("tickers", f)
    return f


def get_orderbook(symbol: str = "ETH/USD") -> tuple[dict, np.ndarray, np.ndarray]:
    pair = KRAKEN_PAIRS[symbol]
    res = _kraken_result(_get("kraken", "https://api.kraken.com/0/public/Depth", {"pair": pair, "count": 200}))
    book = next(iter(res.values()))
    bids = np.array([[float(p), float(v)] for p, v, *_ in book["bids"]])
    asks = np.array([[float(p), float(v)] for p, v, *_ in book["asks"]])
    return liquidity_stats(bids, asks), bids, asks
