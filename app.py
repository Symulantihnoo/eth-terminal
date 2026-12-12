"""ETH Intelligence Terminal – lokalny dashboard (Streamlit + Plotly).

Aplikacja analityczna. NIE jest doradztwem inwestycyjnym, NIE składa zleceń, NIE używa kluczy prywatnych.
Uruchomienie: Uruchom_ETH_Terminal.bat  (okno programu)  lub  streamlit run app.py
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from eth import alerts as al
from eth import backtest as bt
from eth import data as dt
from eth import forecast as fc
from eth import forecast_log as flog
from eth import indicators as ind
from eth import mobile as mob
from eth import engine as eng
from eth import fx as fxm
from eth import risk as rk
from eth import paper as pp
from eth import replay as rp
from eth.dip import RULES as dip_rules
from eth import simple as sp

st.set_page_config(page_title="ETH Intelligence Terminal", page_icon="📟", layout="wide")

GREEN, RED, YELLOW, GREY = "#00e68a", "#ff4d6d", "#ffd166", "#8b9bb4"
TTL = {"5m": 60, "15m": 120, "1h": 300, "4h": 600, "1D": 1800, "1W": 3600}
POS_PATH = dt.DATA_DIR / "positions.json"
SETTINGS_PATH = dt.DATA_DIR / "settings.json"

st.markdown("""
<style>
html, body, [class*="css"], .stMarkdown, .stMetric, .stDataFrame { font-family: 'Consolas','Cascadia Mono','Courier New',monospace !important; }
.block-container { padding-top: 1.2rem; }
.term-box { border:1px solid #1f3b2c; background:#07110c; padding:10px 14px; border-radius:6px; margin-bottom:8px; }
.up { color:#00e68a; font-weight:700 } .dn { color:#ff4d6d; font-weight:700 } .fl { color:#ffd166; font-weight:700 }
.muted { color:#8b9bb4; font-size:0.85rem }
.big { font-size:1.6rem; font-weight:700 }
html, body, .stMarkdown p, .stMarkdown li { font-size: 17px; line-height: 1.55; }
[data-testid="stMetricValue"] { font-size: 1.9rem !important; }
[data-testid="stMetricLabel"] p { font-size: 0.95rem !important; color:#b8c7dc; }
button[data-baseweb="tab"] p { font-size: 1.0rem !important; font-weight: 600; }
.intro { font-size:1.1rem; color:#d6f5e3; margin: 6px 0 14px 0; }
.card { border-radius:10px; padding:16px 20px; margin:10px 0; border:1px solid #23324a; background:#0b1420;
        border-left-width:8px; }
.card-title { font-size:1.25rem; font-weight:700; margin-bottom:8px; color:#ffffff; }
.card-body { font-size:1.08rem; line-height:1.65; color:#e3ecf7; }
.card-ok { border-left-color:#00e68a; } .card-bad { border-left-color:#ff4d6d; }
.card-warn { border-left-color:#ffd166; } .card-info { border-left-color:#7ad7f0; }
.hero { font-size:2.6rem; font-weight:800; color:#ffffff; margin:4px 0 8px 0; }
.card table { font-size:1rem; }
.livebar { border:1px solid #1f3b2c; background:#07110c; border-radius:8px; padding:10px 16px; margin:6px 0 12px 0;
           font-size:1.15rem; }
.liveprice { font-size:1.6rem; }
.pbar-wrap { margin:8px 0; } .pbar-label { font-size:1.02rem; margin-bottom:3px; }
.pbar { height:16px; background:#1b2636; border-radius:8px; overflow:hidden; }
.pbar-fill { height:100%; border-radius:8px; }
.chk { padding:9px 14px; margin:5px 0; border-radius:6px; font-size:1.05rem; background:#0b1420; }
.chk-ok { border-left:6px solid #00e68a; } .chk-no { border-left:6px solid #ff4d6d; }
@media (max-width: 640px) {
  .block-container { padding-left: 0.6rem !important; padding-right: 0.6rem !important; padding-top: 0.6rem; }
  html, body, .stMarkdown p, .stMarkdown li { font-size: 16px; }
  .hero { font-size: 1.9rem; } .big { font-size: 1.15rem; }
  .card { padding: 12px 12px; border-left-width: 6px; } .card-title { font-size: 1.1rem; }
  .card-body { font-size: 1rem; } .livebar { font-size: 0.95rem; } .liveprice { font-size: 1.3rem; }
  [data-testid="stMetricValue"] { font-size: 1.4rem !important; }
  h2 { font-size: 1.3rem !important; }
}
.live-dot { color:#ff4d6d; font-weight:800; font-size:0.9rem; margin-right:8px; }
.warnbox { border:1px solid #ffd166; background:#2a2208; padding:8px 12px; border-radius:6px; color:#ffd166; }
.errbox { border:1px solid #ff4d6d; background:#2a0b12; padding:8px 12px; border-radius:6px; color:#ff9db0; }
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Ustawienia (zapisywane lokalnie)
# ---------------------------------------------------------------------------
DEFAULTS = {
    "refresh_s": 60, "live_s": 5, "thr_1h": 0.5, "thr_4h": 1.0, "thr_24h": 2.5, "thr_7d": 5.0,
    "fee_pct": 0.40, "slip_bp": 5.0, "capital": 10000.0, "capital_ccy": "USD", "risk_pct": 1.0,
    "move_pct": 1.5, "vol_mult": 1.8, "user_levels": "", "edge": 0.10, "allow_short": False,
}


def load_settings() -> dict:
    try:
        return {**DEFAULTS, **json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))}
    except Exception:  # noqa: BLE001
        return dict(DEFAULTS)


def save_settings(s: dict) -> None:
    SETTINGS_PATH.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


S = load_settings()

# ---------------------------------------------------------------------------
# Dostęp z telefonu: połączenia spoza tego komputera wymagają PIN-u
# ---------------------------------------------------------------------------
try:
    CLIENT_IP = st.context.ip_address
except Exception:  # noqa: BLE001
    CLIENT_IP = None
IS_LOCAL = mob.is_local_client(CLIENT_IP)
LAN_MODE = st.get_option("server.address") == "0.0.0.0"

if not IS_LOCAL and not st.session_state.get("pin_ok"):
    st.markdown("## 📟 ETH Terminal")
    st.markdown("🔒 Wpisz 6-cyfrowy PIN widoczny na komputerze (panel po lewej → „📱 iPhone”).")
    tries = st.session_state.get("pin_tries", 0)
    locked_until = st.session_state.get("pin_lock", 0)
    if time.time() < locked_until:
        st.error(f"Za dużo błędnych prób. Spróbuj za {int(locked_until - time.time())} s.")
        st.stop()
    with st.form("pin_form"):
        pin_in = st.text_input("PIN", type="password", max_chars=6)
        ok_btn = st.form_submit_button("Wejdź", width="stretch")
    if ok_btn:
        if pin_in.strip() == mob.get_or_create_pin():
            st.session_state.pin_ok = True
            st.rerun()
        else:
            tries += 1
            st.session_state.pin_tries = tries
            if tries >= 5:
                st.session_state.pin_lock = time.time() + 120
                st.session_state.pin_tries = 0
            st.error("Błędny PIN.")
    st.stop()


@st.cache_data(ttl=60, show_spinner=False)
def c_fx() -> fxm.FxRate:
    """Kurs USD/PLN: rynkowy (Coinbase) co 60 s, kontrola i zapas: NBP."""
    return fxm.get_usd_pln()


FX = c_fx()

with st.sidebar:
    if IS_LOCAL and LAN_MODE:
        with st.expander("📱 iPhone – jak otworzyć na telefonie", expanded=True):
            ips = mob.lan_ips()
            pin = mob.get_or_create_pin()
            if not ips:
                st.warning("Nie znaleziono adresu w sieci Wi-Fi.")
            else:
                url = f"http://{ips[0]}:{mob.LAN_PORT}"
                st.image(mob.qr_png(url), caption="Zeskanuj aparatem iPhone'a", width=220)
                st.markdown(f"**Adres:** `{url}`" + "".join(f"  \nlub `http://{ip}:{mob.LAN_PORT}`" for ip in ips[1:]))
                st.markdown(f"**PIN:** `{pin}`")
                st.markdown("1. iPhone w tym samym Wi-Fi co komputer.\n"
                            "2. Zeskanuj kod aparatem → otwórz w Safari.\n"
                            "3. Wpisz PIN.\n"
                            "4. Safari → przycisk Udostępnij → **Do ekranu początkowego** – pojawi się ikona jak aplikacja.\n"
                            "5. Komputer musi być włączony z otwartym programem.")
                if st.button("🔁 Wygeneruj nowy PIN"):
                    mob.new_pin()
                    st.rerun()
    elif not IS_LOCAL:
        st.caption(f"📱 Połączono z telefonu ({CLIENT_IP}).")
    try:
        _bs = json.loads((dt.DATA_DIR / "bot_status.json").read_text(encoding="utf-8"))
        _age = time.time() - float(_bs.get("last_run", 0))
        _alive = _age < 20 * 60
        st.markdown(f"**🤖 Bot powiadomień:** {'🟢 działa' if _alive else '⚪ nie działa'}"
                    f" · ostatni cykl {int(_age // 60)} min temu  \n"
                    f"Telegram: {'✔ połączony' if _bs.get('telegram') else '✖ niepołączony (skrót „ETH Bot - konfiguracja Telegrama”)'}")
    except Exception:  # noqa: BLE001
        st.markdown("**🤖 Bot powiadomień:** ⚪ jeszcze nie uruchomiony (skrót „ETH Bot - start” na pulpicie)")
    st.markdown("### ⚙️ Ustawienia")
    S["live_s"] = st.select_slider("⚡ Cena na żywo – odświeżanie co (s)", [3, 5, 10, 15, 30], value=S["live_s"],
                                   help="Szybki pasek z aktualną ceną ETH i BTC. Jedno lekkie zapytanie do Kraken – "
                                        "bezpieczne dla limitów API.")
    S["refresh_s"] = st.select_slider("🔄 Pełne odświeżenie analizy co (s)", [30, 60, 120, 300, 600, 900, 1800],
                                      value=S["refresh_s"],
                                      help="Przelicza wykresy, wskaźniki, ryzyko i alerty. Świece i prognozy mają własne "
                                           "czasy cache (5m: 60 s … 1W: 1 h), aby szanować limity API.")
    with st.expander("Progi scenariuszy prognoz (%)", expanded=False):
        S["thr_1h"] = st.number_input("1h ±%", 0.1, 10.0, float(S["thr_1h"]), 0.1)
        S["thr_4h"] = st.number_input("4h ±%", 0.1, 20.0, float(S["thr_4h"]), 0.1)
        S["thr_24h"] = st.number_input("24h ±%", 0.2, 30.0, float(S["thr_24h"]), 0.1)
        S["thr_7d"] = st.number_input("7d ±%", 0.5, 50.0, float(S["thr_7d"]), 0.5)
    with st.expander("Koszty transakcyjne", expanded=False):
        S["fee_pct"] = st.number_input("Prowizja na stronę (%)", 0.0, 2.0, float(S["fee_pct"]), 0.01)
        S["slip_bp"] = st.number_input("Poślizg na stronę (bp)", 0.0, 100.0, float(S["slip_bp"]), 0.5)
        st.caption("Spread pobierany na żywo z książki zleceń Kraken.")
    with st.expander("Kapitał i ryzyko", expanded=True):
        S["capital_ccy"] = st.radio("Waluta kapitału", ["PLN", "USD"], horizontal=True,
                                    index=0 if S.get("capital_ccy") == "PLN" else 1,
                                    help="W jakiej walucie wpisujesz swój kapitał. Obliczenia idą w USD, "
                                         "przeliczane po aktualnym kursie.")
        S["capital"] = st.number_input(f"Kapitał ({'zł' if S['capital_ccy'] == 'PLN' else 'USD/USDT'})",
                                       10.0, 1e9, float(S["capital"]), 100.0)
        if S["capital_ccy"] == "PLN" and FX.ok:
            st.caption(f"= {S['capital'] / FX.rate:,.0f} $ po kursie {FX.rate:.4f}".replace(",", " "))
        S["risk_pct"] = st.slider("Ryzyko na transakcję (%)", 0.1, 3.0, float(S["risk_pct"]), 0.1)
        if S["risk_pct"] > 1.0:
            st.markdown('<div class="warnbox">⚠ Ryzyko powyżej zalecanego zakresu 0,5–1%.</div>', unsafe_allow_html=True)
    with st.expander("Alerty", expanded=False):
        S["move_pct"] = st.number_input("Gwałtowny ruch w 15 min (%)", 0.2, 20.0, float(S["move_pct"]), 0.1)
        S["vol_mult"] = st.number_input("Skok zmienności (× mediana ATR)", 1.1, 5.0, float(S["vol_mult"]), 0.1)
        S["user_levels"] = st.text_input("Twoje poziomy cenowe (oddziel przecinkiem)", S["user_levels"])
    with st.expander("Backtest", expanded=False):
        S["edge"] = st.slider("Próg przewagi P(wzrost)−P(spadek)", 0.0, 0.5, float(S["edge"]), 0.01)
        S["allow_short"] = st.checkbox("Zezwól na SHORT w symulacji", bool(S["allow_short"]))
    if st.button("💾 Zapisz ustawienia", width="stretch"):
        save_settings(S)
        st.success("Zapisano")
    st.markdown("---")
    st.caption("Dane: publiczne API Kraken (główne) i Coinbase Exchange (zapasowe, dłuższa historia). "
               "Brak kluczy, brak zleceń, brak przelewów. To nie jest porada inwestycyjna.")

COSTS_BASE = dict(fee_pct=S["fee_pct"], slippage_bp=S["slip_bp"])

# Kapitał w USD do obliczeń (jeśli wpisany w PLN – przeliczony po aktualnym kursie)
if S.get("capital_ccy") == "PLN":
    if FX.ok:
        CAP_USD = S["capital"] / FX.rate
    else:
        CAP_USD = S["capital"]
        st.sidebar.error("Brak kursu USD/PLN – kapitał potraktowano jako USD. Obliczenia mogą być błędne.")
else:
    CAP_USD = S["capital"]


def cap_txt() -> str:
    """Kapitał w walucie użytkownika (+ odpowiednik)."""
    if S.get("capital_ccy") == "PLN":
        return f"{S['capital']:,.0f} zł (≈ {CAP_USD:,.0f} $)".replace(",", " ")
    return fxm.usd_pln(CAP_USD, FX)


# ---------------------------------------------------------------------------
# Pobieranie danych (cache z TTL = szacunek dla limitów API)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=20, show_spinner=False)
def c_tickers():
    f = dt.get_tickers()
    return f.raw if hasattr(f, "raw") else f.df.to_dict("index"), f.source, f.fetched_at, f.stale, f.warnings


@st.cache_data(ttl=30, show_spinner=False)
def c_book(symbol="ETH/USD"):
    return dt.get_orderbook(symbol)


def c_ohlcv(symbol: str, tf: str) -> dt.Fetched:
    return _c_ohlcv(symbol, tf, int(time.time() // TTL[tf]))


@st.cache_data(show_spinner=False, max_entries=40)
def _c_ohlcv(symbol: str, tf: str, _bucket: int) -> dt.Fetched:
    return dt.get_ohlcv(symbol, tf)


@st.cache_data(ttl=900, show_spinner=False)
def c_history(symbol: str, tf: str, n: int) -> dt.Fetched:
    return dt.get_ohlcv(symbol, tf, history=n)


@st.cache_data(ttl=900, show_spinner=False, max_entries=30)
def c_forecast(horizon: str, thr: float, last_ts: str, data_ok: bool, reason: str):
    tf, h, _ = fc.HORIZONS[horizon]
    hist = c_history("ETH/USD", tf, 3000 if tf == "1h" else 1500)
    return fc.forecast(hist.df, horizon, thr, data_ok=data_ok, data_reason=reason)


def fmt_age(sec: float) -> str:
    return f"{sec:.0f} s" if sec < 120 else (f"{sec / 60:.0f} min" if sec < 7200 else f"{sec / 3600:.1f} h")


def ts_local(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def color_cls(v: float) -> str:
    return "up" if v > 0 else ("dn" if v < 0 else "fl")


# ---------------------------------------------------------------------------
# Auto-odświeżanie
# ---------------------------------------------------------------------------
if "last_full_run" not in st.session_state:
    st.session_state.last_full_run = time.time()


@st.fragment(run_every=f"{S['refresh_s']}s")
def _auto_refresh():
    if time.time() - st.session_state.last_full_run >= S["refresh_s"] - 1:
        st.session_state.last_full_run = time.time()
        st.rerun()


_auto_refresh()

# ---------------------------------------------------------------------------
# NAGŁÓWEK
# ---------------------------------------------------------------------------
st.markdown("## 📟 ETH INTELLIGENCE TERMINAL")
st.caption("Narzędzie analityczne – wyniki są ocenami modeli, nie poradą inwestycyjną. Aplikacja nie zawiera kluczy i nie wykonuje transakcji.")


@st.cache_data(ttl=2, show_spinner=False)
def c_live_ticker():
    """Lekki ticker (1 zapytanie do Kraken) dla paska ceny na żywo. TTL 2 s chroni przed nadmiarem zapytań."""
    return dt.kraken_ticker(["ETH/USD", "BTC/USD"]), time.time()


@st.fragment(run_every=f"{S['live_s']}s")
def _live_price_bar():
    try:
        tk_, at_ = c_live_ticker()
        e, b = tk_["ETH/USD"], tk_["BTC/USD"]
        prev = st.session_state.get("live_prev")
        arrow, cls = ("▲", "up") if prev and e["last"] > prev else (("▼", "dn") if prev and e["last"] < prev else ("●", "fl"))
        if prev is None or e["last"] != prev:
            st.session_state.live_prev = e["last"]
        st.markdown(
            f'<div class="livebar"><span class="live-dot">● NA ŻYWO</span> '
            f'ETH/USD <span class="{cls} liveprice">{arrow} {e["last"]:,.2f} $</span> '
            + (f'<span class="liveprice" style="color:#ffd166">{fxm.pln(e["last"], FX)}</span> ' if FX.ok else "")
            +
            f'<span class="muted">kupno {e["bid"]:,.2f} · sprzedaż {e["ask"]:,.2f}</span> &nbsp;│&nbsp; '
            f'BTC/USD <b>{b["last"]:,.0f} $</b> &nbsp;│&nbsp; '
            f'<span class="muted">Kraken · {datetime.fromtimestamp(at_):%H:%M:%S} · co {S["live_s"]} s</span></div>',
            unsafe_allow_html=True)
    except Exception as exc:  # noqa: BLE001
        st.markdown(f'<div class="warnbox">⚠ Cena na żywo chwilowo niedostępna ({exc}). '
                    'Nie pokazujemy ceny zastępczej.</div>', unsafe_allow_html=True)


_live_price_bar()

errors: list[str] = []
try:
    tick, tick_src, tick_at, tick_stale, tick_warn = c_tickers()
except Exception as exc:  # noqa: BLE001
    tick, tick_src, tick_at, tick_stale, tick_warn = {}, "—", 0, True, [str(exc)]
    errors.append(f"Ceny bieżące niedostępne: {exc}")

try:
    book, bids, asks = c_book()
except Exception as exc:  # noqa: BLE001
    book, bids, asks = None, None, None
    errors.append(f"Książka zleceń niedostępna: {exc}")

frames: dict[str, dt.Fetched] = {}
for tf in dt.TIMEFRAMES:
    try:
        frames[tf] = c_ohlcv("ETH/USD", tf)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Świece ETH/USD {tf}: {exc}")
btc = {}
for tf in ("1h", "1D"):
    try:
        btc[tf] = c_ohlcv("BTC/USD", tf)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Świece BTC/USD {tf}: {exc}")
try:
    eth_usdt_1h = c_ohlcv("ETH/USDT", "1h")
except Exception as exc:  # noqa: BLE001
    eth_usdt_1h = None
    errors.append(f"Świece ETH/USDT 1h: {exc}")

if "1h" not in frames:
    st.markdown('<div class="errbox">❌ Brak danych świecowych ETH – nie można wyświetlić analizy. '
                'Aplikacja nie generuje zastępczych cen.</div>', unsafe_allow_html=True)
    for e in errors:
        st.error(e)
    st.stop()

h1 = ind.add_all(frames["1h"].df.drop(columns="closed"), periods_per_year=365 * 24)
eth_price = tick.get("ETH/USD", {}).get("last") if tick else None
price = float(eth_price) if eth_price else float(h1["close"].iloc[-1])
spread_bp = book["spread_bp"] if book else np.nan
COSTS = rk.Costs(spread_bp=spread_bp if np.isfinite(spread_bp) else 5.0, **COSTS_BASE)

c1, c2, c3 = st.columns(3)
c4, c5, c6 = st.columns(3)
chg24 = (price / h1["close"].iloc[-25] - 1) * 100 if len(h1) > 25 else np.nan
c1.metric("ETH/USD", f"{price:,.2f}", f"{chg24:+.2f}% 24h" if np.isfinite(chg24) else None)
eu = tick.get("ETH/USDT", {}).get("last") if tick else None
c2.metric("ETH/USDT", f"{float(eu):,.2f}" if eu else "—")
bu = tick.get("BTC/USD", {}).get("last") if tick else None
c3.metric("BTC/USD", f"{float(bu):,.0f}" if bu else "—")
vol24 = tick.get("ETH/USD", {}).get("volume_24h") if tick else None
c4.metric("Wolumen 24h (ETH, Kraken)", f"{float(vol24):,.0f}" if vol24 else "—")
c5.metric("Spread", f"{spread_bp:.2f} bp" if np.isfinite(spread_bp) else "—")
corr_1h = np.nan
if "1h" in btc:
    cr = ind.rolling_correlation(frames["1h"].df["close"], btc["1h"].df["close"], 168)
    corr_1h = cr.iloc[-1] if len(cr) else np.nan
c6.metric("Korelacja ETH–BTC (7d, 1h)", f"{corr_1h:.2f}" if np.isfinite(corr_1h) else "—")

src_line = (f"Źródło cen: **{tick_src}** · aktualizacja {ts_local(tick_at) if tick_at else '—'} "
            f"(wiek {fmt_age(time.time() - tick_at) if tick_at else '—'}) · świece: {frames['1h'].source} · "
            f"następne odświeżenie co {S['refresh_s']} s")
if tick and "_crosscheck" in tick:
    src_line += f" · kontrola Coinbase: {tick['_crosscheck']['coinbase_eth_usd']:,.2f} (odchylenie {tick['_crosscheck']['deviation_pct']:.2f}%)"
st.markdown(f'<span class="muted">{src_line}</span>', unsafe_allow_html=True)
if FX.ok:
    _nbp = f" · kurs NBP {FX.nbp:.4f} ({FX.nbp_date})" if FX.nbp else ""
    _when = datetime.fromtimestamp(FX.fetched_at).strftime("%H:%M:%S") if FX.fetched_at else "—"
    st.markdown(
        f'<div class="livebar">💱 <b>1 USD = {FX.rate:.4f} zł</b> '
        f'<span class="muted">({FX.source}, aktualizacja {_when}{_nbp})</span> &nbsp;│&nbsp; '
        f'<b>1 ETH {fxm.pln(price, FX, 2)}</b> &nbsp;│&nbsp; BTC {fxm.pln(float(bu), FX) if bu else "—"}'
        f'<br><span class="muted">Kwoty w zł to przeliczenie poglądowe – bank, kantor i giełda stosują własny kurs i marżę.</span></div>',
        unsafe_allow_html=True)
    for _w in FX.warnings:
        if "Brak kontroli" not in _w:
            st.markdown(f'<div class="warnbox">⚠ Kurs PLN: {_w}</div>', unsafe_allow_html=True)
else:
    st.markdown('<div class="warnbox">⚠ Brak kursu USD/PLN – kwoty w złotówkach są ukryte (nie zgadujemy kursu).</div>',
                unsafe_allow_html=True)

stale_msgs = [f"{tf}: {', '.join(f.warnings)}" for tf, f in frames.items() if f.stale or f.warnings]
if tick_stale or tick_warn:
    stale_msgs.append("Ceny bieżące: " + ", ".join(tick_warn or ["nieaktualne"]))
if tick_at and time.time() - tick_at > 180:
    stale_msgs.append(f"Ceny bieżące mają {fmt_age(time.time() - tick_at)} – mogą być NIEAKTUALNE")
if stale_msgs:
    st.markdown('<div class="warnbox">⚠ OSTRZEŻENIE O DANYCH: ' + " | ".join(stale_msgs) + "</div>", unsafe_allow_html=True)
for e in errors:
    st.markdown(f'<div class="errbox">❌ {e}</div>', unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Obliczenia wspólne
# ---------------------------------------------------------------------------
trend_rows, trend_scores, trend_labels = [], {}, {}
for tf, f in frames.items():
    d = ind.add_all(f.df.drop(columns="closed"))
    if len(d) < 30:
        continue
    lab, sc = ind.trend_label(d.iloc[-1])
    trend_scores[tf], trend_labels[tf] = sc, lab
    last = d.iloc[-1]
    trend_rows.append({"Interwał": tf, "Trend": lab, "Wynik": sc, "Cena": last["close"], "RSI": last["rsi"],
                       "ADX": last["adx"], "ATR %": last["atr_pct"], "EMA20": last["ema20"], "EMA50": last["ema50"],
                       "EMA200": last["ema200"], "Świec": len(d), "Ostatnia świeca (UTC)": d.index[-1].strftime("%Y-%m-%d %H:%M")})

levels = ind.support_resistance(frames["4h"].df if "4h" in frames else frames["1h"].df)
atr_now = float(h1["atr"].iloc[-1])
atr_pct_series = h1["atr_pct"].dropna().tail(500)
atr_pctile = float((atr_pct_series < atr_pct_series.iloc[-1]).mean()) if len(atr_pct_series) else 0.5

# Prognozy
hist_status = {}
for tf, n in (("1h", 3000), ("1D", 1500)):
    try:
        hf = c_history("ETH/USD", tf, n)
        ok = not hf.stale and not hf.warnings
        hist_status[tf] = (hf, ok, "; ".join(hf.warnings) or ("dane nieaktualne" if hf.stale else ""))
    except Exception as exc:  # noqa: BLE001
        hist_status[tf] = (None, False, str(exc))

THR = {"1h": S["thr_1h"], "4h": S["thr_4h"], "24h": S["thr_24h"], "7d": S["thr_7d"]}
forecasts: dict[str, fc.ForecastResult] = {}
with st.spinner("Liczenie prognoz (walk-forward)…"):
    for hz, (tf, h, _) in fc.HORIZONS.items():
        hf, ok, reason = hist_status[tf]
        if hf is None:
            forecasts[hz] = fc.ForecastResult(hz, THR[hz], False, reason=f"Brak historii: {reason}")
            continue
        try:
            forecasts[hz] = c_forecast(hz, THR[hz], str(hf.df.index[-1]), ok, reason)
        except Exception as exc:  # noqa: BLE001
            forecasts[hz] = fc.ForecastResult(hz, THR[hz], False, reason=f"Błąd modelu: {exc}")
        if forecasts[hz].reliable:
            try:
                flog.log_forecast(forecasts[hz], tf, h)
            except Exception:  # noqa: BLE001
                pass
try:
    flog.settle({tf: v[0].df for tf, v in hist_status.items() if v[0] is not None})
except Exception:  # noqa: BLE001
    pass

data_ok = not frames["1h"].stale and not tick_stale and np.isfinite(spread_bp)
f24 = forecasts.get("24h")
depth = (book["bid_depth_usd_1.0"] + book["ask_depth_usd_1.0"]) if book else 0
last1h = h1.iloc[-1]
sc_long = rk.trade_scenario("LONG", price, atr_now, levels, COSTS, 1.0, last1h["ema20"], last1h["ema50"])
sc_short = rk.trade_scenario("SHORT", price, atr_now, levels, COSTS, 1.0, last1h["ema20"], last1h["ema50"])
risk = rk.assess({
    "trend_scores": {k: trend_scores.get(k) for k in ("1h", "4h", "1D")},
    "trend_labels": {k: trend_labels.get(k) for k in ("1h", "4h", "1D") if k in trend_labels},
    "atr_pct_pctile": atr_pctile, "rsi": float(last1h["rsi"]), "macd_hist": float(last1h["hist"]),
    "probs": f24.probs if (f24 and f24.reliable) else None,
    "rr_long": sc_long["rr_do_poziomu"], "rr_short": sc_short["rr_do_poziomu"],
    "spread_bp": spread_bp if np.isfinite(spread_bp) else 20, "depth_usd": depth, "data_ok": data_ok,
})

# Pozycje użytkownika
try:
    positions = json.loads(POS_PATH.read_text(encoding="utf-8"))
except Exception:  # noqa: BLE001
    positions = []

# Alerty
engine = al.AlertEngine()
user_levels = []
for x in S["user_levels"].split(","):
    try:
        user_levels.append(float(x.strip().replace(" ", "")))
    except ValueError:
        pass
f5 = frames.get("5m")
ret15 = (price / f5.df["close"].iloc[-4] - 1) * 100 if f5 is not None and len(f5.df) > 4 else None
new_alerts = engine.evaluate({
    "price": price, "ret_15m_pct": ret15, "levels": levels, "trend_labels": trend_labels,
    "atr_pct": float(last1h["atr_pct"]), "atr_pct_median": float(atr_pct_series.median()) if len(atr_pct_series) else None,
    "risk_decision": risk.decision, "positions": positions, "data_ok": data_ok,
}, {"move_pct": S["move_pct"], "vol_mult": S["vol_mult"], "user_levels": user_levels})
for a in new_alerts:
    st.toast(f"🔔 [{a.severity}] {a.message}")

# Pasek decyzji
dec_icon = {"LONG": ("▲", "up"), "SHORT": ("▼", "dn"), "WAIT": ("⏸", "fl")}[risk.decision]
st.markdown(
    f'<div class="term-box"><span class="big {dec_icon[1]}">{dec_icon[0]} OCENA MODELU: {risk.decision} – '
    f'{ {"LONG": "warunki raczej sprzyjają kupnu", "SHORT": "przewaga spadków – nie kupuj w pośpiechu", "WAIT": "czekaj, brak wyraźnej przewagi"}[risk.decision] }</span>'
    f' &nbsp; <span class="muted">Risk Score LONG {risk.score_long:.0f}/100 · SHORT {risk.score_short:.0f}/100 '
    f'(wyższy = bardziej niekorzystne warunki wg modelu; to nie jest prawdopodobieństwo straty)</span></div>',
    unsafe_allow_html=True)

tabs = st.tabs(["✋ PROSTA: kupiłem – kiedy sprzedać?", "🎮 ĆWICZENIA NA NIBY", "🐕 Nie dla psa dla pana to",
                "🟢 PODSUMOWANIE", "🤖 ASYSTENT: kupić czy czekać?", "📈 Rynek", "🔮 Prognozy",
                "⚖️ Ryzyko i scenariusze", "🧮 Kalkulator", "🧪 Weryfikacja i backtest", "🔔 Alerty", "ℹ️ Metodologia"])
tab_simple, tab_paper, tab_dog, tab_summary, tab_asst, tabs = tabs[0], tabs[1], tabs[2], tabs[3], tabs[4], tabs[5:]


# ---------------------------------------------------------------------------
# 0. PODSUMOWANIE – prostym językiem, dla osób bez doświadczenia
# ---------------------------------------------------------------------------
def usd(x: float, dec: int = 0) -> str:
    """Kwota w USD z odpowiednikiem w PLN, np. '1 790 $ (≈ 7 194 zł)'."""
    return fxm.usd_pln(x, FX, dec)


def card(title: str, body: str, kind: str = "info") -> None:
    st.markdown(f'<div class="card card-{kind}"><div class="card-title">{title}</div>'
                f'<div class="card-body">{body}</div></div>', unsafe_allow_html=True)


with tab_summary:
    st.markdown('<div class="intro">To jest skrót najważniejszych informacji, napisany zwykłym językiem. '
                'Nie musisz znać się na giełdzie. Szczegóły dla zaawansowanych są w kolejnych zakładkach.</div>',
                unsafe_allow_html=True)

    # 1. Cena
    d1 = frames.get("1D")
    chg7 = (price / d1.df["close"].iloc[-8] - 1) * 100 if d1 is not None and len(d1.df) > 8 else np.nan
    chg30 = (price / d1.df["close"].iloc[-31] - 1) * 100 if d1 is not None and len(d1.df) > 31 else np.nan

    def chg_txt(v, okres):
        if not np.isfinite(v):
            return ""
        if abs(v) < 0.3:
            return f"W ciągu {okres} cena praktycznie się nie zmieniła ({v:+.1f}%)."
        word, arrow = ("wzrosła", "▲") if v > 0 else ("spadła", "▼")
        return f"{arrow} W ciągu {okres} cena <b>{word} o {abs(v):.1f}%</b>."

    card("💰 Ile teraz kosztuje 1 ETH?",
         f'<div class="hero">{usd(price, 2)}</div>'
         f'{chg_txt(chg24, "ostatnich 24 godzin")}<br>{chg_txt(chg7, "ostatnich 7 dni")}<br>{chg_txt(chg30, "ostatnich 30 dni")}'
         f'<br><span class="muted">ETH (Ethereum) to druga największa kryptowaluta. Cena w dolarach amerykańskich.</span>')

    # 2. Świeżość danych
    age = time.time() - tick_at if tick_at else 1e9
    if stale_msgs or errors or age > 180:
        card("📡 Czy dane są aktualne?", "⚠ <b>NIE w pełni.</b> Część danych może być nieaktualna. "
             "Nie podejmuj na ich podstawie żadnych decyzji, dopóki ostrzeżenie nie zniknie.", "warn")
    else:
        card("📡 Czy dane są aktualne?", f"✔ <b>Tak.</b> Ceny pobrano {fmt_age(age)} temu z giełdy Kraken "
             f"i sprawdzono z giełdą Coinbase. Odświeżanie co {S['refresh_s']} sekund.", "ok")

    col1, col2 = st.columns(2)
    with col1:
        # 3. Trend
        n_up = sum(1 for v in trend_scores.values() if v >= 2)
        n_dn = sum(1 for v in trend_scores.values() if v <= -2)
        n_all = len(trend_scores)
        long_term = trend_scores.get("1D", 0)
        lt_txt = ("w dłuższym terminie (dni–tygodnie) rośnie" if long_term >= 2 else
                  "w dłuższym terminie (dni–tygodnie) spada" if long_term <= -2 else
                  "w dłuższym terminie (dni–tygodnie) nie ma wyraźnego kierunku")
        if n_dn > n_up and n_dn >= n_all / 2:
            card("🧭 W którą stronę idzie rynek?", f"▼ <b>Przeważnie W DÓŁ.</b> Na {n_dn} z {n_all} sprawdzanych wykresów "
                 f"(od 5 minut do 1 tygodnia) cena spada. Cena {lt_txt}.", "bad")
        elif n_up > n_dn and n_up >= n_all / 2:
            card("🧭 W którą stronę idzie rynek?", f"▲ <b>Przeważnie W GÓRĘ.</b> Na {n_up} z {n_all} sprawdzanych wykresów "
                 f"(od 5 minut do 1 tygodnia) cena rośnie. Cena {lt_txt}.", "ok")
        else:
            card("🧭 W którą stronę idzie rynek?", f"◆ <b>BEZ WYRAŹNEGO KIERUNKU.</b> Wykresy pokazują mieszane sygnały "
                 f"({n_up} w górę, {n_dn} w dół, reszta w bok). Cena {lt_txt}.", "warn")

        # 4. Nerwowość rynku
        if atr_pctile >= 0.8:
            card("🌊 Jak bardzo rynek się teraz rusza?", f"⚠ <b>BARDZO NERWOWO.</b> Ceny skaczą mocniej niż przez "
                 f"{atr_pctile:.0%} czasu w ostatnich tygodniach. Łatwo o dużą stratę w krótkim czasie.", "bad")
        elif atr_pctile >= 0.5:
            card("🌊 Jak bardzo rynek się teraz rusza?", f"◆ <b>DOŚĆ ŻYWO.</b> Ruchy cen są większe niż zwykle "
                 f"(mocniejsze niż przez {atr_pctile:.0%} czasu w ostatnich tygodniach).", "warn")
        else:
            card("🌊 Jak bardzo rynek się teraz rusza?", "✔ <b>SPOKOJNIE.</b> Ruchy cen są mniejsze niż zwykle.", "ok")

    with col2:
        # 5. Prognoza 24h prostym językiem
        r24 = forecasts.get("24h")
        if r24 is None or not r24.reliable:
            card("🔮 Co może się stać w ciągu doby?", "<b>Brak wiarygodnej prognozy.</b> "
                 f"Powód: {r24.reason if r24 else 'brak danych'}", "warn")
        else:
            p_dn, p_fl, p_up = r24.probs
            t = r24.threshold
            body = (f"W podobnych sytuacjach w przeszłości, w ciągu następnych 24 godzin:<br>"
                    f"▲ cena <b>wzrosła o ponad {t}%</b> – w ok. <b>{p_up * 100:.0f} na 100</b> przypadków<br>"
                    f"◆ cena <b>została w okolicy</b> (zmiana mniejsza niż ±{t}%) – w ok. <b>{p_fl * 100:.0f} na 100</b><br>"
                    f"▼ cena <b>spadła o ponad {t}%</b> – w ok. <b>{p_dn * 100:.0f} na 100</b>")
            if r24.metrics.get("skill_vs_bazowy", 0) <= 0.01:
                body += ("<br><br>⚠ <b>Uwaga:</b> sprawdziliśmy ten model na historii – <b>nie przewiduje lepiej</b> niż "
                         "zwykła statystyka z przeszłości. Traktuj to jako ciekawostkę, nie wskazówkę.")
            card("🔮 Co może się stać w ciągu doby?", body, "info")

        # 6. Ważne poziomy
        sup = levels["supports"][0][0] if levels["supports"] else None
        res_ = levels["resistances"][0][0] if levels["resistances"] else None
        body = ""
        if res_:
            body += f"🔺 <b>„Sufit” (opór): ok. {usd(res_)}</b> – tu cena ostatnio przestawała rosnąć.<br>"
        if sup:
            body += f"🔻 <b>„Podłoga” (wsparcie): ok. {usd(sup)}</b> – tu cena ostatnio przestawała spadać.<br>"
        body += ('<span class="muted">Jeśli cena przebije „podłogę”, często spada dalej; jeśli przebije „sufit”, '
                 'często rośnie dalej. To nie jest reguła, tylko częsty wzorzec.</span>')
        card("📏 Ważne poziomy cen", body or "Brak wyraźnych poziomów.", "info")

    # 7. Werdykt
    if risk.decision == "LONG":
        card("🚦 Co z tego wynika według modelu?",
             "🟢 <b>Warunki są raczej sprzyjające dla kupna</b> (model nazywa to „LONG”).<br>"
             "To NIE znaczy, że cena na pewno wzrośnie. Jeśli kupujesz – tylko małą kwotę i z zaplanowanym "
             "„stop loss” (patrz niżej).", "ok")
    elif risk.decision == "SHORT":
        card("🚦 Co z tego wynika według modelu?",
             "🔴 <b>Model widzi przewagę spadków</b> (nazywa to „SHORT”).<br>"
             "Dla początkującego oznacza to przede wszystkim: <b>to nie jest dobry moment na kupowanie</b>. "
             "Zarabianie na spadkach wymaga ryzykownych narzędzi (pożyczki, dźwignia) – <b>nie dla początkujących</b>.", "bad")
    else:
        card("🚦 Co z tego wynika według modelu?",
             "🟡 <b>CZEKAJ.</b> Sygnały są niejasne albo ryzyko jest wysokie. "
             "Brak działania to też decyzja – często najlepsza, gdy nie ma przewagi.", "warn")

    # 8. Gdybym chciał kupić
    ps0 = rk.position_size(CAP_USD, S["risk_pct"], price, sc_long["stop_loss"], COSTS)
    if "błąd" not in ps0:
        card("🧮 Gdybyś jednak chciał(a) kupić – ile maksymalnie?",
             f"Masz ustawiony kapitał <b>{cap_txt()}</b> i zgodę na ryzyko <b>{S['risk_pct']:.1f}%</b> "
             f"(czyli maks. strata ok. <b>{usd(CAP_USD * S['risk_pct'] / 100)}</b>).<br>"
             f"➜ Kup najwyżej <b>{ps0['ilość_ETH']:.4f} ETH</b> (za ok. <b>{usd(ps0['wartość_pozycji_USDT'])}</b>).<br>"
             f"➜ Ustaw zlecenie <b>„stop loss” na {usd(sc_long['stop_loss'], 2)}</b> – jeśli cena spadnie do tego poziomu, "
             f"giełda sprzeda automatycznie, a strata wyniesie ok. <b>{usd(ps0['maks_strata_USDT'])}</b> (z opłatami).<br>"
             f"➜ Pierwszy cel zysku („take profit”): <b>{usd(sc_long['tp'][0], 2)}</b>.<br>"
             '<span class="muted">Kapitał i ryzyko zmienisz w panelu po lewej (sekcja „Kapitał i ryzyko”). '
             'Przy gwałtownych spadkach strata może być większa niż planowana.</span>', "info")

    # 9. Zasady bezpieczeństwa
    card("🛡️ 5 zasad dla początkujących",
         "1. Inwestuj tylko pieniądze, których utrata nie zrujnuje Ci życia.<br>"
         "2. Nigdy nie używaj dźwigni ani pożyczek.<br>"
         "3. Przed zakupem zaplanuj, przy jakiej cenie wychodzisz ze stratą (stop loss).<br>"
         "4. Ta aplikacja to narzędzie do nauki i analizy – <b>nie jest poradą inwestycyjną</b> i nie zgaduje przyszłości.<br>"
         "5. Nie podawaj nikomu haseł ani kluczy do giełdy – ta aplikacja ich nigdy nie potrzebuje.", "warn")

    with st.expander("📖 Słowniczek – co znaczą trudne słowa?"):
        st.markdown("""
| Słowo | Co znaczy |
|---|---|
| **ETH / Ethereum** | Kryptowaluta, której cenę tu śledzimy |
| **USD / USDT** | Dolar amerykański / „cyfrowy dolar” (stablecoin) używany na giełdach |
| **Trend** | Kierunek, w którym cena porusza się przez dłuższy czas |
| **Wsparcie („podłoga”)** | Cena, przy której spadki często się zatrzymywały |
| **Opór („sufit”)** | Cena, przy której wzrosty często się zatrzymywały |
| **LONG** | Kupno w nadziei, że cena wzrośnie |
| **SHORT** | Zarabianie na spadku ceny – wymaga specjalnych, ryzykownych narzędzi |
| **WAIT** | Czekaj – brak wyraźnej przewagi |
| **Stop Loss (SL)** | Automatyczna sprzedaż przy określonej cenie, żeby ograniczyć stratę |
| **Take Profit (TP)** | Automatyczna sprzedaż przy cenie, przy której chcesz zrealizować zysk |
| **Zmienność** | Jak mocno i szybko skacze cena |
| **Risk Score** | Ocena modelu 0–100: im wyżej, tym gorsze warunki. To NIE jest szansa na stratę |
| **Prowizja / spread / poślizg** | Koszty transakcji: opłata giełdy, różnica cen kupna i sprzedaży, gorsza cena przy szybkim ruchu |
| **Dźwignia** | Handel za pożyczone pieniądze – można stracić więcej niż się wpłaciło |
| **Backtest** | Sprawdzenie, jak strategia poradziłaby sobie w przeszłości (symulacja) |
""")
    st.markdown('<span class="muted">Chcesz więcej szczegółów? Kliknij zakładki u góry: „Rynek” (wykresy), '
                '„Prognozy”, „Ryzyko”, „Kalkulator”.</span>', unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 0b. ASYSTENT – czy warto wejść, kiedy może być lepiej, jak ryzykowne, kiedy sprzedać
# ---------------------------------------------------------------------------
def pct_bar(value: float, label: str) -> str:
    col = "#00e68a" if value >= 70 else ("#ffd166" if value >= 45 else "#ff4d6d")
    return (f'<div class="pbar-wrap"><div class="pbar-label">{label}: <b>{value:.0f}%</b></div>'
            f'<div class="pbar"><div class="pbar-fill" style="width:{max(2, min(100, value)):.0f}%;background:{col}"></div>'
            f'</div></div>')


with tab_asst:
    st.markdown('<div class="intro">Asystent sprawdza listę prostych warunków i mówi, czy <b>według modelu</b> '
                'teraz jest dobry moment na kupno, na co czekać i ile możesz stracić. Asystent sam niczego nie kupuje '
                'ani nie sprzedaje. Decyzja zawsze należy do Ciebie.</div>', unsafe_allow_html=True)

    A = eng.assistant_eval(price, frames, last1h, levels, trend_scores, forecasts, risk, atr_pctile, data_ok)
    conds, n_ok, readiness, model_fav, overall = A["conds"], A["n_ok"], A["readiness"], A["model_fav"], A["overall"]
    verdict, vkind, vtxt = A["verdict"], A["vkind"], A["vtxt"]
    probs_ref, dD = A["probs_ref"], A["dD"]
    atr_d, atr_d_pct = A["atr_d"], A["atr_d_pct"]
    f4 = forecasts.get("4h")

    a1, a2 = st.columns([1.1, 1])
    with a1:
        card("Czy warto teraz wejść (kupić)?",
             f'<div class="hero">{verdict}</div>{vtxt}<br><br>'
             + pct_bar(overall, "Ocena okazji wg modelu")
             + pct_bar(readiness, f"Spełnione warunki ({n_ok} z {len(conds)})")
             + pct_bar(model_fav, "Korzystność warunków (100 − Risk Score)")
             + '<span class="muted">Te procenty to <b>ocena modelu</b>, a NIE szansa na zysk. '
               '100% nie oznacza pewnego zarobku.</span>', vkind)
    with a2:
        if probs_ref is not None:
            src_h = "24h" if (f24 and f24.reliable) else "4h"
            thr_h = THR[src_h]
            card(f"📊 Historyczne szanse w ciągu {src_h}",
                 pct_bar(probs_ref[2] * 100, f"▲ wzrost o ponad {thr_h}%")
                 + pct_bar(probs_ref[1] * 100, f"◆ zmiana mniejsza niż ±{thr_h}%")
                 + pct_bar(probs_ref[0] * 100, f"▼ spadek o ponad {thr_h}%")
                 + '<span class="muted">Na podstawie podobnych sytuacji z przeszłości. Model na tym horyzoncie '
                   + ("<b>nie przewiduje lepiej</b> niż zwykła statystyka." if
                      (forecasts[src_h].metrics.get("skill_vs_bazowy", 0) <= 0.01) else "jest nieco lepszy od statystyki.")
                 + "</span>", "info")
        else:
            card("📊 Historyczne szanse", "Brak wiarygodnej prognozy.", "warn")

    # --- Checklista ---------------------------------------------------------------------------
    st.markdown("#### ✅ Lista warunków kupna")
    st.markdown("".join(
        f'<div class="chk {"chk-ok" if ok else "chk-no"}">{"✔ TAK" if ok else "✖ NIE"} &nbsp; {txt}</div>'
        for ok, txt, _ in conds), unsafe_allow_html=True)

    # --- Kiedy może być lepiej -------------------------------------------------------------
    missing = [(txt, need) for ok, txt, need in conds if not ok]
    if missing:
        body = "Lepszy moment na kupno będzie, gdy spełnią się te warunki:<br>" + "".join(
            f"<br>➜ <b>{txt}</b><br>&nbsp;&nbsp;&nbsp;{need}" for txt, need in missing)
        body += ('<br><br><span class="muted">Nikt nie wie, <b>kiedy</b> to nastąpi – może za kilka godzin, '
                 'może za kilka tygodni, a może wcale. Asystent pokaże zmianę oceny tutaj i w zakładce Alerty. '
                 'Możesz też wpisać ważne ceny jako swoje alerty w panelu po lewej (sekcja „Alerty”).</span>')
        card("⏳ Kiedy może być lepiej? (czego wypatrywać)", body, "info")
    else:
        card("⏳ Kiedy może być lepiej?", "Wszystkie warunki są teraz spełnione. Gdyby któryś przestał być spełniony, "
             "asystent to pokaże.", "ok")

    # --- Jak ryzykowne ----------------------------------------------------------------------
    worst_d, best_d, dd90 = A["worst_d"], A["best_d"], A["dd90"]
    ps_a = rk.position_size(CAP_USD, S["risk_pct"], price, sc_long["stop_loss"], COSTS)
    pos_val = ps_a.get("wartość_pozycji_USDT", 0.0)
    risk_word = A["risk_word"]
    rkind = {"WYSOKIE": "bad", "ŚREDNIE": "warn", "UMIARKOWANE": "ok"}[risk_word]
    card(f"⚠️ Jak ryzykowne to jest? Ryzyko teraz: {risk_word}",
         f"• W typowy dzień cena ETH zmienia się o ok. <b>±{atr_d_pct:.1f}%</b> (ok. ±{usd(atr_d)} na 1 ETH).<br>"
         f"• Najgorszy dzień w ostatnich 90 dniach: <b>{worst_d:+.1f}%</b>, najlepszy: <b>{best_d:+.1f}%</b>.<br>"
         f"• Największy spadek od szczytu w ostatnich 90 dniach: <b>{dd90:.1f}%</b>.<br>"
         f"• Gdybyś kupił(a) za <b>{usd(pos_val)}</b> (kwota z kalkulatora), to w typowy dzień wartość zmieniałaby się "
         f"o ok. <b>±{usd(pos_val * atr_d_pct / 100)}</b>, a w dzień taki jak najgorszy z 90 dni straciłbyś/straciłabyś "
         f"ok. <b>{usd(abs(pos_val * worst_d / 100))}</b>.<br>"
         f"• Z ustawionym stop loss planowana strata to ok. <b>{usd(ps_a.get('maks_strata_USDT', 0))}</b> "
         f"({S['risk_pct']:.1f}% kapitału). Przy nagłym skoku ceny może być większa.<br>"
         f"<span class='muted'>Kryptowaluty należą do najbardziej ryzykownych inwestycji. Możesz stracić dużą część "
         f"wpłaconych pieniędzy.</span>", rkind)

    # --- Plan, jeśli kupujesz -----------------------------------------------------------------
    card("🧭 Plan, jeśli mimo wszystko kupujesz (wejście i wyjście)",
         f"1. <b>Kup</b> najwyżej <b>{ps_a.get('ilość_ETH', 0):.4f} ETH</b> (≈ {usd(pos_val)}).<br>"
         f"2. <b>Od razu ustaw stop loss</b> na <b>{usd(sc_long['stop_loss'], 2)}</b> – sprzedaj, jeśli cena tam spadnie.<br>"
         f"3. <b>Sprzedaj 1/3</b> przy <b>{usd(sc_long['tp'][0], 2)}</b> (TP1) i przesuń stop loss na cenę zakupu.<br>"
         f"4. <b>Sprzedaj kolejną 1/3</b> przy <b>{usd(sc_long['tp'][1], 2)}</b> (TP2).<br>"
         f"5. <b>Resztę</b> sprzedaj przy <b>{usd(sc_long['tp'][2], 2)}</b> (TP3) albo gdy cena spadnie o 2× typowy ruch "
         f"od najwyższego punktu.<br>"
         f"6. <b>Sprzedaj wszystko</b>, jeśli nastąpi: {sc_long['unieważnienie'][0].lower() + sc_long['unieważnienie'][1:]} "
         f"(świeca 4h = wykres 4-godzinny).<br>"
         '<span class="muted">Kwoty uwzględniają opłaty giełdy. Kapitał i % ryzyka zmienisz w panelu po lewej.</span>',
         "info")

    # --- Asystent sprzedaży dla zapisanych pozycji ------------------------------------------
    st.markdown("#### 💼 Asystent sprzedaży – Twoje zapisane pozycje")
    if not positions:
        st.markdown('<div class="card card-info"><div class="card-body">Nie masz zapisanych pozycji. Jeśli coś kupisz, '
                    'wpisz to w zakładce <b>🧮 Kalkulator → Otwarte pozycje</b> (cena zakupu, stop loss, TP1–TP3, ilość) '
                    'i kliknij „Zapisz pozycje”. Wtedy asystent podpowie tu, kiedy według planu sprzedawać.'
                    '</div></div>', unsafe_allow_html=True)
    else:
        down_trend = trend_scores.get("1h", 0) <= -2 and trend_scores.get("4h", 0) <= -2
        for p in positions:
            try:
                e_, sl_, q_ = float(p.get("wejście")), float(p.get("SL")), float(p.get("ilość_ETH") or 0)
            except (TypeError, ValueError):
                continue
            sgn = 1 if p.get("kierunek", "LONG") == "LONG" else -1
            tps_ = []
            for k in ("TP1", "TP2", "TP3"):
                try:
                    tps_.append(float(p.get(k)))
                except (TypeError, ValueError):
                    tps_.append(np.nan)
            pnl_pct = sgn * (price / e_ - 1) * 100
            pnl_usd = sgn * (price - e_) * q_
            hit = [i for i, t in enumerate(tps_) if np.isfinite(t) and sgn * (price - t) >= 0]
            if sgn * (price - sl_) <= 0:
                adv, kind = "🔴 SPRZEDAJ – cena osiągnęła Twój stop loss. Trzymaj się planu.", "bad"
            elif hit and max(hit) >= 2:
                adv, kind = "🟢 Osiągnięto TP3 – według planu sprzedaj resztę pozycji.", "ok"
            elif hit and max(hit) == 1:
                adv, kind = "🟢 Osiągnięto TP2 – według planu sprzedaj kolejną część, resztę chroń stop lossem.", "ok"
            elif hit:
                adv, kind = "🟢 Osiągnięto TP1 – według planu sprzedaj ok. 1/3 i przesuń stop loss na cenę zakupu.", "ok"
            elif sgn > 0 and down_trend and pnl_pct > 0:
                adv, kind = "🟡 Jesteś na plusie, ale trend krótkoterminowy jest spadkowy – rozważ zabezpieczenie zysku.", "warn"
            elif sgn > 0 and down_trend:
                adv, kind = "🟡 Trend krótkoterminowy jest spadkowy – pilnuj stop lossa, nie dokupuj.", "warn"
            else:
                adv, kind = "⚪ TRZYMAJ zgodnie z planem – żaden poziom nie został osiągnięty.", "info"
            card(f"Pozycja {p.get('id') or ''} ({p.get('kierunek', 'LONG')}) – wynik {pnl_pct:+.2f}% ({pnl_usd:+,.2f} $)",
                 f"<b>{adv}</b><br><span class='muted'>Zakup {usd(e_, 2)} · stop loss {usd(sl_, 2)} · "
                 + " · ".join(f"TP{i + 1} {usd(t, 2)}" for i, t in enumerate(tps_) if np.isfinite(t))
                 + f" · ilość {q_:.4f} ETH · wynik bez opłat</span>", kind)

    # --- Wiarygodność asystenta -------------------------------------------------------------
    try:
        if f4 and f4.reliable and f4.oos is not None:
            bt4 = bt.run_all(hist_status["1h"][0].df, f4.oos, 4, COSTS, edge=S["edge"])
            if "tabela" in bt4:
                tb = bt4["tabela"].set_index("strategia")
                m_ret = float(tb.iloc[0]["zwrot_%"])
                bh_ret = float(tb.loc["Kup i trzymaj", "zwrot_%"])
                card("🔍 Na ile ufać asystentowi?",
                     f"Sprawdziliśmy sygnały modelu na ostatnich tygodniach, których model wcześniej „nie widział” "
                     f"(symulacja z opłatami, {bt4['okres'][0]:%d.%m}–{bt4['okres'][1]:%d.%m}): "
                     f"model <b>{m_ret:+.1f}%</b>, zwykłe kupno i trzymanie <b>{bh_ret:+.1f}%</b>.<br>"
                     + ("⚠ <b>Model w tym okresie tracił pieniądze.</b> Traktuj asystenta jako pomoc w myśleniu i "
                        "dyscyplinie (stop loss, wielkość pozycji), a nie jako maszynę do zarabiania."
                        if m_ret <= 0 else
                        "Wynik dodatni w symulacji nie gwarantuje zysków w przyszłości.")
                     + "<br><span class='muted'>To symulacja historyczna, nie realne wyniki.</span>",
                     "warn" if m_ret <= 0 else "info")
    except Exception:  # noqa: BLE001
        pass
    st.markdown('<span class="muted">Asystent nie jest doradcą inwestycyjnym. Pokazuje wynik prostych reguł i modelu '
                'statystycznego na danych historycznych.</span>', unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 0c. PROSTA – wpisz, za ile kupiłeś; program i bot mówią, kiedy sprzedać
# ---------------------------------------------------------------------------
HREFS = sp.history_refs(frames)


def _rnd(x: float) -> float:
    step = 100 if x >= 2000 else 10
    return round(x / step) * step


def _hold_form(prev: dict | None) -> None:
    k = "e" if prev else "n"
    mode_lbl = st.radio("Jak długo chcesz trzymać ETH?",
                        ["📅 Długo (miesiące) – sam ustawiam ceny sprzedaży, np. 10 000 zł",
                         "⏱️ Krótko (dni–tygodnie) – plan ułoży program"],
                        index=1 if prev and prev.get("mode", "short") == "short" else 0, key=f"mode_{k}")
    mode = "short" if mode_lbl.startswith("⏱") else "long"
    ccy_lbl = st.radio("W jakiej walucie wpisujesz ceny?", ["zł (PLN)", "$ (USD)"], horizontal=True,
                       index=1 if prev and prev.get("ccy") == "USD" else 0, key=f"ccy_{k}")
    ccy = "USD" if ccy_lbl.startswith("$") else "PLN"
    if ccy == "PLN" and not FX.ok:
        st.error("Brak kursu złotówki – wpisz ceny w $ albo spróbuj za chwilę.")
        return
    rate = FX.rate if ccy == "PLN" else 1.0
    ref = price * rate
    with st.form(f"simple_hold_form_{k}"):
        buy_in = st.number_input("Za ile kupiłeś(-aś) 1 ETH? (cena za jedną sztukę)", min_value=0.0,
                                 value=float(prev["buy"]) if prev else 0.0, step=10.0, format="%.2f",
                                 help="Znajdziesz ją na giełdzie w historii zleceń („cena” / „price”). "
                                      "Nie wpisuj tu całej wydanej kwoty, tylko cenę za 1 ETH.")
        amt_in = st.number_input("Ile ETH kupiłeś(-aś)? (nieobowiązkowe – wtedy podam, ile sprzedać przy każdym celu)",
                                 min_value=0.0, value=float(prev.get("amount_eth", 0)) if prev else 0.0,
                                 step=0.01, format="%.6f")
        c1, c2 = st.columns(2)
        prev_dt = datetime.fromtimestamp(prev["bought_at"]) if prev else datetime.now()
        d_in = c1.date_input("Kiedy kupiłeś(-aś)?", value=prev_dt.date(), format="DD.MM.YYYY")
        t_in = c2.time_input("O której (mniej więcej)?", value=prev_dt.time().replace(second=0, microsecond=0))
        targets, fracs, sl_in, tr_in = [], [], None, None
        if mode == "long":
            st.markdown("**🎯 Przy jakich cenach sprzedawać?** (w " + ("zł" if ccy == "PLN" else "$")
                        + " za 1 ETH; wpisz 0, żeby pominąć cel)")
            if HREFS:
                bits = []
                if "max_1y" in HREFS:
                    bits.append(f"najwyżej w ostatnim roku: <b>{sp.money(HREFS['max_1y'] * rate, ccy, 0)}</b>")
                if "max_2y" in HREFS:
                    bits.append(f"w 2 latach: <b>{sp.money(HREFS['max_2y'] * rate, ccy, 0)}</b>")
                if "ath" in HREFS:
                    bits.append(f"rekord: <b>{sp.money(HREFS['ath'] * rate, ccy, 0)}</b> "
                                f"({HREFS['ath_date']:%m.%Y})")
                st.markdown('<span class="muted">Dla porównania – teraz ' + sp.money(ref, ccy, 0) + "; "
                            + ", ".join(bits) + " (przeliczone po dzisiejszym kursie).</span>",
                            unsafe_allow_html=True)
            pt = prev.get("tp", []) if prev and prev.get("mode") == "long" else []
            pf = prev.get("tp_frac", []) if prev and prev.get("mode") == "long" else []
            dflt_t = [_rnd(ref * m_) for m_ in (1.4, 2.0, 2.5)]
            dflt_f = [30, 30, 40]
            cols = st.columns(3)
            for i in range(3):
                with cols[i]:
                    targets.append(st.number_input(f"Cel {i + 1} – cena", min_value=0.0, step=100.0, format="%.0f",
                                                   value=float(pt[i]) if i < len(pt) else (float(dflt_t[i]) if not pt else 0.0),
                                                   key=f"t{i}_{k}"))
                    if i < 2:
                        fracs.append(st.number_input(f"Sprzedaj przy celu {i + 1} (% pozycji)", 0, 100, step=5,
                                                     value=int(round(pf[i] * 100)) if i < len(pf) else dflt_f[i],
                                                     key=f"f{i}_{k}") / 100)
                    else:
                        st.caption("Przy ostatnim celu: sprzedaj resztę.")
            sl_in = st.select_slider("🛑 Stop loss – sprzedaj wszystko, jeśli cena spadnie od ceny zakupu o (%)",
                                     [5, 10, 15, 20, 25, 30, 40, 50],
                                     value=int(prev["sl_pct"]) if prev and prev.get("mode") == "long"
                                     and int(prev["sl_pct"]) in (5, 10, 15, 20, 25, 30, 40, 50) else 20,
                                     key=f"sl_{k}",
                                     help=f"ETH zmienia się typowo o ±{A['atr_d_pct']:.1f}% dziennie, a w ostatnich "
                                          f"90 dniach spadł maks. o {abs(A['dd90']):.0f}% od szczytu. Przy długim "
                                          "trzymaniu zbyt ciasny stop loss sprzeda Ci ETH na zwykłym wahnięciu.")
            tr_in = st.select_slider("🛡️ Po osiągnięciu 1. celu sprzedaj resztę, jeśli cena spadnie od szczytu o (%)",
                                     [10, 15, 20, 25, 30],
                                     value=int(prev.get("trail_pct", 15)) if prev and prev.get("mode") == "long"
                                     and int(prev.get("trail_pct", 15)) in (10, 15, 20, 25, 30) else 15,
                                     key=f"tr_{k}")
        go_btn = st.form_submit_button("💾 Zapisz – pilnuj tego zakupu", width="stretch", type="primary")
    if go_btn:
        if buy_in <= 0:
            st.error("Wpisz cenę zakupu 1 ETH.")
            return
        if not (0.2 * ref <= buy_in <= 5 * ref):
            st.error(f"Ta cena wygląda podejrzanie (teraz 1 ETH ≈ {sp.money(ref, ccy)}). Sprawdź, czy wpisujesz "
                     "cenę za 1 ETH i w dobrej walucie.")
            return
        if mode == "long" and sum(fracs[:sum(1 for t in targets if t > 0) - 1]) > 1.0:
            st.error("Suma procentów do sprzedaży przekracza 100%.")
            return
        when = min(time.time(), datetime.combine(d_in, t_in).timestamp())
        try:
            if mode == "long":
                tg = [(t, f) for t, f in zip(targets, fracs + [1.0]) if t > 0]
                hold = sp.make_hold(buy_in, ccy, amt_in, A["atr_d_pct"], S["fee_pct"], when, mode="long",
                                    targets=[t for t, _ in tg], fracs=[f for _, f in tg], sl_pct=sl_in,
                                    trail_pct=tr_in)
            else:
                hold = sp.make_hold(buy_in, ccy, amt_in, A["atr_d_pct"], S["fee_pct"], when)
        except ValueError as exc:
            st.error(str(exc))
            return
        sp.save_hold(hold)
        st.success("Zapisano. Bot sprawdza to co minutę i sam napisze na Telegramie, kiedy sprzedać.")
        time.sleep(0.6)
        st.rerun()


with tab_simple:
    st.markdown('<div class="intro">Wpisz, <b>za ile kupiłeś(-aś) ETH</b> i (jeśli chcesz) <b>przy jakich cenach '
                'chcesz sprzedać</b>. Program pokaże, <b>jakie zlecenia ustawić na giełdzie</b>, żeby sprzedała sama, '
                'a <b>bot napisze na Telegramie</b>, gdy cena zbliży się do celu albo trzeba coś zrobić. '
                'Program niczego nie sprzedaje sam.</div>', unsafe_allow_html=True)
    HOLD = sp.load_hold()
    if HOLD is None:
        card("1️⃣ Kupiłeś(-aś) ETH? Wpisz dane poniżej",
             "Wystarczy cena za 1 ETH. Jeśli trzymasz długo – wpisz też ceny, przy których chcesz sprzedawać.", "info")
        _hold_form(None)
    else:
        hc = HOLD["ccy"]
        m = lambda x, d=2: sp.money(x, hc, d)  # noqa: E731
        fx_rate = FX.rate if FX.ok else None
        peak_usd = sp.peak_since(frames["1h"].df, HOLD["bought_at"], price)
        EV = sp.evaluate(HOLD, price, peak_usd, fx_rate, trend_scores)
        stg = EV["stage"]
        if not data_ok:
            card("⚠ Dane mogą być nieaktualne", "Nie podejmuj decyzji, dopóki ostrzeżenie nie zniknie.", "warn")
        if EV["price"] is None:
            card(sp.stage_title(HOLD, stg), sp.stage_text(HOLD, stg), sp.stage_kind(stg))
        else:
            px = EV["price"]
            pnl_amt = f" ({'+' if EV['pnl_amt'] >= 0 else '−'}{m(abs(EV['pnl_amt']))})" if EV["pnl_amt"] is not None else ""
            up = EV["pnl_pct"] >= 0
            card("Co teraz zrobić?",
                 f'<div class="hero">{sp.stage_title(HOLD, stg)}</div>{sp.stage_text(HOLD, stg)}<br><br>'
                 f'Kupiłeś(-aś) po <b>{m(HOLD["buy"])}</b> · teraz <b>{m(px)}</b><br>'
                 f'Wynik: <b>{"▲ zysk" if up else "▼ strata"} {EV["pnl_pct"]:+.2f}%{pnl_amt}</b> '
                 f'<span class="muted">(po opłatach giełdy {HOLD["fee_pct"]:.2f}% przy kupnie i sprzedaży)</span>',
                 sp.stage_kind(stg))
            if EV["near"]:
                card(sp.stage_title(HOLD, EV["near"]), sp.stage_text(HOLD, EV["near"]), "warn")

            # --- Drabinka poziomów ---------------------------------------------------------------
            def row(label: str, lvl: float, reached: bool, note: str = "") -> str:
                dist = (lvl / px - 1) * 100
                mark = "✔ OSIĄGNIĘTY" if reached else f"{dist:+.1f}% od teraz"
                return (f'<div class="chk {"chk-ok" if reached else "chk-no"}" style="opacity:1">'
                        f'<b>{label}: {m(lvl)}</b> &nbsp; · {mark}{note}</div>')

            tp = HOLD["tp"]
            rows = [row(f"🎯 Cel {i + 1} – {sp.target_label(HOLD, i)}", tp[i], EV["peak"] >= tp[i])
                    for i in range(len(tp) - 1, -1, -1)]
            rows.append(f'<div class="chk" style="border-left:4px solid #8ab4ff"><b>📍 TERAZ: {m(px)}</b> '
                        f'&nbsp; · zakup {m(HOLD["buy"])}</div>')
            if EV["trail"] is not None:
                rows.append(row("🛡️ Stop ochronny – sprzedaj resztę, jeśli spadnie tutaj", EV["trail"], False,
                                f" · najwyżej od zakupu było {m(EV['peak'])}"))
            else:
                rows.append(row("🛑 Stop loss – sprzedaj wszystko, jeśli spadnie tutaj", HOLD["sl"], False,
                                f" · strata ok. {HOLD['sl_pct'] + 2 * HOLD['fee_pct']:.1f}%"))
            st.markdown("#### 🪜 Twój plan sprzedaży")
            st.markdown("".join(rows), unsafe_allow_html=True)
            if hc == "PLN" and FX.ok:
                st.caption(f"Ceny w zł liczone z ceny ETH w $ po kursie {FX.rate:.4f} ({FX.source}). "
                           "Giełda w złotówkach może pokazywać cenę różniącą się o ułamek procenta.")

            # --- Zlecenia na giełdzie -------------------------------------------------------------
            amt = HOLD.get("amount_eth") or 0
            fr = HOLD.get("tp_frac") or [1 / len(tp)] * len(tp)

            def qty(i: int) -> str:
                if not amt:
                    return sp.target_label(HOLD, i).replace("sprzedaj ", "")
                q = amt - sum(amt * f for f in fr[:-1]) if i == len(tp) - 1 else amt * fr[i]
                return f"<b>{q:.4f} ETH</b>"

            sl_now = EV["trail"] if EV["trail"] is not None else HOLD["sl"]
            orders = (f"<b>Zlecenie 1 – STOP LOSS</b> (ochrona przed dużą stratą)<br>"
                      f"&nbsp;&nbsp;typ: <b>Stop loss</b> (czasem „Stop market”) · strona: <b>Sprzedaj</b> · "
                      f"cena aktywacji: <b>{m(sl_now)}</b> · ilość: <b>{'całość' if not amt else f'{amt:.4f} ETH'}</b><br>"
                      f"&nbsp;&nbsp;Gdy cena spadnie do tego poziomu, giełda sprzeda sama – nawet gdy śpisz.<br><br>")
            for i in range(len(tp)):
                if EV["peak"] >= tp[i]:
                    continue
                orders += (f"<b>Zlecenie {i + 2} – SPRZEDAŻ PRZY CELU {i + 1}</b><br>&nbsp;&nbsp;typ: <b>Limit</b> · "
                           f"strona: <b>Sprzedaj</b> · cena: <b>{m(tp[i])}</b> · ilość: {qty(i)}<br>"
                           f"&nbsp;&nbsp;Gdy cena dojdzie do {m(tp[i], 0)}, giełda sprzeda sama.<br><br>")
            orders += ("⚠ <b>Ważne:</b> na większości giełd ETH czekające w jednym zleceniu jest „zablokowane” i nie "
                       "może jednocześnie czekać w drugim (stop loss + sprzedaż limit na te same ETH). Masz 2 wyjścia:<br>"
                       "&nbsp;&nbsp;<b>A)</b> jeśli giełda ma zlecenie <b>OCO</b> („jedno anuluje drugie”) albo "
                       "<b>TP/SL</b> – dla każdej części ustaw w nim naraz cel i stop loss;<br>"
                       "&nbsp;&nbsp;<b>B)</b> jeśli nie ma – ustaw tylko <b>stop loss na całość</b>. Gdy cena zbliży się "
                       "do celu, bot napisze 🔔 „zbliża się cel” – wtedy anuluj stop loss, ustaw sprzedaż limit na część "
                       "i nowy stop loss na resztę.<br>"
                       "Po osiągnięciu 1. celu przesuń stop loss na resztę <b>co najmniej na "
                       f"{m(HOLD['breakeven'])}</b> (cena zakupu z opłatami) – wtedy nie stracisz na tej transakcji.<br>"
                       '<span class="muted">Jakie zlecenia obsługuje Twoja giełda, sprawdzisz w jej pomocy. Jeśli giełda '
                       "pokazuje ceny w innej walucie (np. € na Krakenie) – przelicz poziomy.</span>")
            card("🏦 Jakie zlecenia ustawić na giełdzie, żeby sprzedała sama", orders, "info")

            # --- Jak śledzić rynek ---------------------------------------------------------------
            rate = (FX.rate if (hc == "PLN" and FX.ok) else 1.0)
            hist = ""
            if "ath" in HREFS:
                hist = (f"• <b>Historia:</b> rekord ETH to ok. {m(HREFS['ath'] * rate, 0)} ({HREFS['ath_date']:%m.%Y})"
                        + (f", w ostatnim roku najwyżej {m(HREFS['max_1y'] * rate, 0)}" if "max_1y" in HREFS else "")
                        + f". Do Twojego {len(tp)}. celu cena musi wzrosnąć o <b>{(tp[-1] / px - 1) * 100:+.0f}%</b>. "
                        "To, że cena kiedyś tam była, <b>nie znaczy, że wróci</b> – ani kiedy. Dlatego cele + stop loss: "
                        "jeśli się mylisz, strata jest ograniczona.<br>")
            weak_tf = "dziennym (1D)" if HOLD.get("mode") == "long" else "1h i 4h"
            card("👀 Jak śledzić rynek i wiedzieć, kiedy sprzedać",
                 "• <b>Nie musisz patrzeć na wykres.</b> Bot sprawdza cenę co minutę i sam napisze na Telegramie:<br>"
                 f"&nbsp;&nbsp;🔔 cena blisko celu ({HOLD.get('near_pct', 0.02) * 100:.1f}% przed) – czas ustawić zlecenie,<br>"
                 "&nbsp;&nbsp;🟢 cel osiągnięty – ile sprzedać,<br>"
                 f"&nbsp;&nbsp;🟠 po celu cena spadła o {HOLD.get('trail_pct', 0):.0f}% od szczytu – sprzedaj resztę,<br>"
                 f"&nbsp;&nbsp;🟡 jesteś na plusie, a trend na wykresie {weak_tf} odwrócił się w dół,<br>"
                 "&nbsp;&nbsp;⚠️ cena blisko stop lossa – sprawdź zlecenie.<br>"
                 "• <b>Sprzedawaj w częściach.</b> Nikt nie trafia w sam szczyt. Sprzedaż części przy pierwszym celu "
                 "chroni Cię, gdy cena nie dojdzie do kolejnego.<br>"
                 + hist +
                 "• <b>Trzymaj się planu.</b> Nie podnoś celów z chciwości, gdy rośnie, i nie obniżaj stop lossa ze "
                 "strachu, gdy spada. Plan zmieniaj na spokojnie, nie w trakcie gwałtownego ruchu.<br>"
                 "• Zyski ze sprzedaży kryptowalut rozlicza się w PIT-38 – zapisuj ceny kupna i sprzedaży.", "info")
        with st.expander("✏️ Popraw dane zakupu albo cele sprzedaży"):
            _hold_form(HOLD)
        if st.button("✅ Sprzedałem(-am) wszystko – usuń", width="stretch"):
            sp.clear_hold()
            st.rerun()
        st.markdown('<span class="muted">' + (
            "Plan długoterminowy: Twoje cele i stop loss. Po 1. celu stop podąża za najwyższą ceną i nie spada poniżej "
            "ceny zakupu z opłatami." if HOLD.get("mode") == "long" else
            "Plan krótkoterminowy: stop loss = cena zakupu − 2× typowy dzienny ruch ETH (4–15%), cele = 1, 2 i 3 razy "
            "ta odległość w górę (plus opłaty). Po 1. celu stop podąża za ceną i nie spada poniżej ceny zakupu.")
            + " To reguły planu, a nie przepowiednia – cena może spaść bez ostrzeżenia. Nie jest to porada "
              "inwestycyjna.</span>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 0d. ĆWICZENIA NA NIBY – wirtualne konto prowadzone przez bota
# ---------------------------------------------------------------------------
with tab_paper:
    st.markdown('<div class="intro"><b>To NIE są prawdziwe pieniądze.</b> Bot prowadzi wirtualne konto: gdy wyśle '
                'sygnał 🟢 „warunki sprzyjają kupnu”, „kupuje” na niby i potem „sprzedaje” według planu (stop loss, '
                'cele 1–3, stop ochronny) – z opłatami i poślizgiem. Po kilku tygodniach zobaczysz, <b>czy sygnały '
                'bota w ogóle zarabiają</b>, zanim zaryzykujesz własne pieniądze.</div>', unsafe_allow_html=True)
    ACC = pp.load()
    pending = pp.CMD_PATH.exists()
    if ACC is None:
        card("⏳ Konto ćwiczeniowe jeszcze nie istnieje",
             "Bot założy je przy najbliższym sprawdzeniu rynku (do 1 minuty), o ile działa "
             "(skrót „ETH Bot - start”).", "warn")
    else:
        PS = pp.stats(ACC, price)
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Stan konta (na niby)", usd(PS["equity"]), f"{PS['ret_pct']:+.2f}%")
        k2.metric("Gdybyś po prostu kupił i trzymał", f"{PS['bh_pct']:+.2f}%",
                  help="Zmiana ceny ETH od założenia konta ćwiczeniowego – do porównania.")
        k3.metric("Zakończone transakcje", f"{PS['n']}",
                  f"{PS['wins']} na plus" if PS["n"] else None)
        k4.metric("Najgłębszy spadek konta", f"{PS['max_dd']:.1f}%")
        st.caption(f"Konto założone {datetime.fromtimestamp(ACC['created']):%d.%m.%Y %H:%M} "
                   f"({PS['days']:.0f} dni temu) z kwotą {usd(ACC['start_usd'])}. "
                   f"Ćwiczenia {'✔ włączone' if ACC.get('enabled', True) else '⏸ wstrzymane'}.")

        # Werdykt prostym językiem
        if PS["n"] < 5:
            card("📋 Co z tego wynika?",
                 f"Za mało danych ({PS['n']} z min. 5–10 zakończonych transakcji), żeby cokolwiek ocenić. "
                 "Sygnały wejścia są rzadkie – to może potrwać tygodnie. <b>Do tego czasu nie traktuj sygnałów bota "
                 "jako sprawdzonych.</b>", "info")
        elif PS["ret_pct"] <= 0 or PS["ret_pct"] < PS["bh_pct"]:
            card("📋 Co z tego wynika?",
                 f"⚠ Po {PS['n']} transakcjach sygnały bota <b>{'tracą' if PS['ret_pct'] <= 0 else 'zarabiają mniej niż zwykłe trzymanie'}</b> "
                 f"({PS['ret_pct']:+.1f}% vs kup i trzymaj {PS['bh_pct']:+.1f}%). Na tej podstawie <b>nie warto</b> "
                 "kierować się nimi prawdziwymi pieniędzmi.", "bad")
        else:
            card("📋 Co z tego wynika?",
                 f"Po {PS['n']} transakcjach konto ćwiczeniowe jest na plusie ({PS['ret_pct']:+.1f}%, lepiej niż "
                 f"trzymanie {PS['bh_pct']:+.1f}%). To zachęcające, ale mała liczba transakcji może być przypadkiem; "
                 "przeszłe wyniki nie gwarantują przyszłych.", "ok")

        o = ACC.get("open")
        if o:
            pk = sp.peak_since(frames["1h"].df, o["opened"], price)
            ev_o = sp.evaluate(o["plan"], price, pk, None, trend_scores)
            val = o["qty_left"] * price
            card(f"📂 Otwarta transakcja na niby – {ev_o['pnl_pct']:+.2f}%",
                 f"„Kupiono” {o['qty']:.4f} ETH po {usd(o['entry'], 2)} "
                 f"({datetime.fromtimestamp(o['opened']):%d.%m %H:%M}) · zostało {o['qty_left']:.4f} ETH "
                 f"(teraz warte {usd(val)})<br>Stop: <b>{usd(ev_o['stop'], 2)}</b> · cele "
                 + " / ".join(usd(t, 2) for t in o["plan"]["tp"]), "info")
        else:
            card("📂 Brak otwartej transakcji", "Bot czeka na sygnał 🟢 „warunki sprzyjają kupnu”. "
                 "Wtedy „kupi” na niby i napisze o tym na Telegramie (wiadomości z dopiskiem [NA NIBY]).", "info")

        cl = ACC.get("closed", [])
        if cl:
            st.markdown("#### 📜 Zakończone transakcje (na niby)")
            st.dataframe(pd.DataFrame([{
                "kupno": datetime.fromtimestamp(t["opened"]).strftime("%d.%m %H:%M"),
                "sprzedaż": datetime.fromtimestamp(t["closed"]).strftime("%d.%m %H:%M"),
                "cena kupna $": round(t["entry"], 2), "śr. cena sprzedaży $": round(t["avg_exit"], 2),
                "wynik %": round(t["pnl_pct"], 2), "wynik $": round(t["pnl_usd"], 2),
                "wynik": "▲ zysk" if t["pnl_usd"] > 0 else "▼ strata", "powód": t["reason"],
            } for t in reversed(cl)]), width="stretch", hide_index=True)
            eh = pd.DataFrame(ACC.get("equity_hist", []) + [[time.time(), PS["equity"]]], columns=["t", "konto $"])
            eh["t"] = pd.to_datetime(eh["t"], unit="s")
            st.line_chart(eh.set_index("t"), height=220)

    st.markdown("#### ⚙️ Sterowanie")
    if pending:
        st.info("Polecenie czeka na bota – zostanie wykonane w ciągu minuty.")
    c1, c2 = st.columns(2)
    with c1:
        if ACC is not None:
            en = ACC.get("enabled", True)
            if st.button("⏸ Wstrzymaj ćwiczenia" if en else "▶ Wznów ćwiczenia", width="stretch"):
                pp.write_command({"enabled": not en})
                st.rerun()
    with c2:
        with st.popover("🔄 Zacznij od nowa", width="stretch"):
            st.write(f"Usunie historię ćwiczeń i założy nowe konto z kwotą {cap_txt()} (kapitał z panelu po lewej).")
            if st.button("Tak, zacznij od nowa", type="primary"):
                pp.write_command({"cmd": "reset", "start_usd": CAP_USD})
                st.rerun()
    st.markdown('<span class="muted">Symulacja działa tylko wtedy, gdy działa bot (komputer włączony). Ceny sprawdzane '
                'co ok. minutę – przy gwałtownym spadku „sprzedaż” wychodzi po gorszej cenie niż stop loss, jak w '
                'realu. Wyniki symulacji to nie są realne zyski ani straty i nie gwarantują przyszłych wyników.'
                '</span>', unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 0e. NIE DLA PSA DLA PANA TO – analiza wsteczna: kiedy bot by wszedł w ostatnich dniach
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False, max_entries=6)
def cached_replay(settings: dict, days: int, hour_key: str) -> dict:  # hour_key: przeliczenie co godzinę
    return rp.replay(settings, days)


with tab_dog:
    st.markdown('<div class="intro"><b>Co by było, gdyby…</b> Bot cofa się w czasie i godzina po godzinie sprawdza, '
                'jaką ocenę wystawiłby wtedy – <b>znając tylko dane z tamtej chwili</b>, bez zaglądania w przyszłość. '
                'Widzisz, <b>kiedy by wszedł</b> (sygnał 🟢), czego brakowało, gdy nie wchodził, i jak skończyłoby się '
                'wirtualne konto prowadzone według jego planu. To symulacja – nie realny wynik.</div>',
                unsafe_allow_html=True)
    days_bt = st.select_slider("Ile dni wstecz", options=[3, 5, 7, 10, 14, 20, 30], value=10, key="dog_days")
    with st.spinner(f"Przeliczam {days_bt * 24} godzin oceny bota (do ok. 30 s)…"):
        try:
            RP = cached_replay({**S, "capital_usd": CAP_USD}, days_bt, datetime.now().strftime("%Y%m%d%H"))
        except Exception as exc:  # noqa: BLE001
            RP = None
            card("⚠ Nie udało się przeliczyć analizy", f"Spróbuj za chwilę. Szczegóły: {exc}", "warn")
    if RP is not None and not RP["timeline"].empty:
        TL, ENT, AST = RP["timeline"], RP["entries"], RP["acc_stats"]
        cnt = TL["code"].value_counts()
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Ile razy bot by wszedł", f"{len(ENT)}×")
        k2.metric("Konto na niby wg planu bota", f"{AST['ret_pct']:+.2f}%",
                  help="Wirtualne konto: kupno przy sygnale 🟢, sprzedaż wg planu (stop loss, cele 1–3, stop ochronny), "
                       "z prowizją i poślizgiem. Na koniec okresu otwarta pozycja liczona po bieżącej cenie.")
        k3.metric("Gdybyś kupił i trzymał", f"{RP['bh_pct']:+.2f}%",
                  help="Zmiana ceny ETH od początku okresu do teraz (z jedną prowizją przy kupnie byłoby ciut gorzej).")
        k4.metric("Godziny 🟢 / 🟡 / 🔴", f"{cnt.get('BUY', 0)} / {cnt.get('WATCH', 0)} / {cnt.get('NO', 0)}")

        # Wykres: cena + kolor oceny + momenty wejścia
        figd = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.7, 0.3], vertical_spacing=0.04)
        figd.add_trace(go.Scatter(x=TL.index, y=TL["price"], mode="lines", name="Cena ETH $",
                                  line=dict(color="#c9d1d9", width=1.6)), row=1, col=1)
        for code, colr, nm in (("BUY", GREEN, "🟢 kupno"), ("WATCH", YELLOW, "🟡 obserwuj"), ("NO", RED, "🔴 nie wchodź")):
            m = TL[TL["code"] == code]
            figd.add_trace(go.Scatter(x=m.index, y=m["price"], mode="markers", name=nm,
                                      marker=dict(color=colr, size=5)), row=1, col=1)
        if not ENT.empty:
            e2 = ENT.dropna(subset=["wejście"])
            figd.add_trace(go.Scatter(x=e2["sygnał"], y=e2["wejście"], mode="markers+text", name="WEJŚCIE bota",
                                      text=["▲ wejście"] * len(e2), textposition="bottom center",
                                      marker=dict(symbol="triangle-up", size=16, color=GREEN,
                                                  line=dict(color="white", width=1))), row=1, col=1)
        DE = RP.get("dip", {}).get("window", {}).get("entries", pd.DataFrame())
        if not DE.empty:
            de2 = DE.dropna(subset=["wejście"])
            figd.add_trace(go.Scatter(x=de2["sygnał"], y=de2["wejście"], mode="markers+text", name="🎣 łowca dołków",
                                      text=["🎣"] * len(de2), textposition="top center",
                                      marker=dict(symbol="triangle-up", size=14, color="#ff9f1c",
                                                  line=dict(color="white", width=1))), row=1, col=1)
        figd.add_trace(go.Scatter(x=TL.index, y=TL["overall"], mode="lines", name="Ocena okazji %",
                                  line=dict(color="#58a6ff", width=1.4)), row=2, col=1)
        figd.add_hline(y=70, line=dict(color=GREEN, dash="dash"), row=2, col=1,
                       annotation_text="próg wejścia 70%", annotation_position="top left")
        figd.update_layout(template="plotly_dark", height=520, paper_bgcolor="#050b08", plot_bgcolor="#050b08",
                           margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h", y=1.08))
        figd.update_yaxes(title_text="$", row=1, col=1)
        figd.update_yaxes(title_text="ocena %", range=[0, 100], row=2, col=1)
        st.plotly_chart(figd, width="stretch")

        if ENT.empty:
            b = rp.closest(TL)
            card(f"🐕 Przez {days_bt} dni bot ani razu by nie wszedł",
                 f"Ocena okazji ani razu nie doszła do progu 70%. <b>Najbliżej było {b['t']:%d.%m %H:%M}</b> "
                 f"(ocena {b['overall']:.0f}%, cena {usd(b['price'])}).<br>Brakowało wtedy: "
                 + "".join(f"<br>✘ {m}" for m in b["missing"])
                 + f"<br><br>W tym czasie ETH zmieniło się o <b>{RP['bh_pct']:+.1f}%</b> – "
                 + ("bot ochroniłby Cię przed tym spadkiem." if RP["bh_pct"] < 0 else
                    "tym razem czekanie oznaczało przegapienie wzrostu."), "info")
        else:
            st.markdown("#### 📍 Kiedy bot by wszedł i co było potem")
            show = ENT.copy()
            show["sygnał"] = show["sygnał"].dt.strftime("%d.%m %H:%M")
            show = show.rename(columns={"sygnał": "kiedy (UTC)", "wejście": "cena wejścia $", "po_24h_%": "po 24h %",
                                        "max_wzrost_48h_%": "maks. wzrost w 48h %",
                                        "max_spadek_48h_%": "maks. spadek w 48h %", "do_teraz_%": "do teraz %"})
            st.dataframe(show.round(2), width="stretch", hide_index=True)
            acc = RP["account"]
            if acc["closed"]:
                st.markdown("#### 🎮 Transakcje konta na niby (plan bota)")
                st.dataframe(pd.DataFrame([{
                    "kupno": datetime.fromtimestamp(t["opened"]).strftime("%d.%m %H:%M"),
                    "sprzedaż": datetime.fromtimestamp(t["closed"]).strftime("%d.%m %H:%M"),
                    "cena kupna $": round(t["entry"], 2), "śr. sprzedaż $": round(t["avg_exit"], 2),
                    "wynik %": round(t["pnl_pct"], 2), "powód": t["reason"]} for t in acc["closed"]]),
                    width="stretch", hide_index=True)
            if acc["open"]:
                st.caption(f"Na koniec okresu jedna transakcja jest wciąż otwarta (kupno po {usd(acc['open']['entry'], 2)}).")
            better = AST["ret_pct"] > RP["bh_pct"]
            card("📋 Co z tego wynika?",
                 f"Wejścia bota dały {AST['ret_pct']:+.2f}% wobec {RP['bh_pct']:+.2f}% przy zwykłym trzymaniu – "
                 + ("<b>lepiej niż trzymanie</b>." if better else "<b>gorzej niż trzymanie</b>.")
                 + f" Pamiętaj: {len(ENT)} wejść w {days_bt} dni to bardzo mała próba – może to być przypadek.",
                 "ok" if better and AST["ret_pct"] > 0 else "warn")
    if RP is not None and RP.get("dip"):
        st.markdown("---")
        st.markdown("### 🎣 Łowca dołków – tryb odważny (ryzykowny)")
        st.markdown('<div class="intro">Zamiast czekać na odwrócenie trendu, ten tryb próbuje kupić <b>po mocnym spadku, '
                    'gdy widać pierwsze oznaki odbicia</b>. Reguły ustalone z góry (nie dopasowane do wyników):'
                    + "".join(f"<br>• {r}" for r in dip_rules) +
                    '<br>To „łapanie spadającego noża” – cena często spada dalej, dlatego zawsze ze stop lossem.</div>',
                    unsafe_allow_html=True)
        DW, DL = RP["dip"]["window"], RP["dip"]["long"]
        for lab, D, nd in ((f"Ostatnie {days_bt} dni", DW, days_bt), (f"Sprawdzian na {DL['days']} dniach", DL, DL["days"])):
            st.markdown(f"**{lab}**")
            a1, a2, a3, a4 = st.columns(4)
            a1.metric("Sygnały łowcy", f"{len(D['entries'])}×")
            a2.metric("Konto na niby", f"{D['acc_stats']['ret_pct']:+.2f}%")
            a3.metric("Transakcje na plus", f"{D['acc_stats']['wins']} z {D['acc_stats']['n']}",
                      help="Zakończone transakcje. Otwarta na koniec okresu liczona po bieżącej cenie w wyniku konta.")
            a4.metric("Kup i trzymaj", f"{D['bh_pct']:+.2f}%")
        if not DL["entries"].empty:
            with st.expander(f"📍 Wszystkie sygnały łowcy z {DL['days']} dni"):
                sh = DL["entries"].copy()
                sh["sygnał"] = sh["sygnał"].dt.strftime("%d.%m %H:%M")
                st.dataframe(sh.rename(columns={"sygnał": "kiedy (UTC)", "wejście": "cena $", "po_24h_%": "po 24h %",
                                                "max_wzrost_48h_%": "maks. wzrost 48h %",
                                                "max_spadek_48h_%": "maks. spadek 48h %", "do_teraz_%": "do teraz %"})
                             .round(2), width="stretch", hide_index=True)
                cl_d = DL["account"]["closed"]
                if cl_d:
                    st.dataframe(pd.DataFrame([{
                        "kupno": datetime.fromtimestamp(t["opened"]).strftime("%d.%m %H:%M"),
                        "sprzedaż": datetime.fromtimestamp(t["closed"]).strftime("%d.%m %H:%M"),
                        "wynik %": round(t["pnl_pct"], 2), "powód": t["reason"]} for t in cl_d]),
                        width="stretch", hide_index=True)
        ls = DL["acc_stats"]
        good = ls["n"] >= 5 and ls["ret_pct"] > 0 and ls["ret_pct"] > DL["bh_pct"]
        if good:
            verdict_d = ("Na historii łowca wypadł na plus i lepiej niż trzymanie. Mała próba – może to być przypadek; "
                         "możesz włączyć powiadomienia na próbę.", "ok")
        elif ls["n"] < 5:
            verdict_d = (f"Za mało zakończonych transakcji ({ls['n']}), żeby uczciwie ocenić ten tryb. Wynik konta "
                         f"{ls['ret_pct']:+.2f}% (trzymanie {DL['bh_pct']:+.2f}%). Jeśli włączysz powiadomienia – "
                         "traktuj je jako eksperyment, małymi kwotami.", "warn")
        else:
            verdict_d = (f"Na historii łowca <b>tracił</b> ({ls['ret_pct']:+.2f}%, na plus {ls['wins']} z {ls['n']}). "
                         "Odbicia w tym okresie najczęściej okazywały się chwilowe. Mniejsza strata niż przy trzymaniu "
                         f"({DL['bh_pct']:+.2f}%) wynika głównie z tego, że konto było przez większość czasu w gotówce.",
                         "bad")
        card("📋 Co z tego wynika dla łowcy dołków?", verdict_d[0]
             + "<br><br>Powiadomienia łowcy w Telegramie są <b>domyślnie wyłączone</b>. Włączysz je komendą "
               "<b>/dolki wl</b>, wyłączysz <b>/dolki wyl</b>.", verdict_d[1])
    st.markdown('<span class="muted">Jak liczone: ten sam kod oceny co bot, dla każdej zamkniętej godziny, tylko z danych '
                'znanych w tamtej chwili. Świece 4h i dzienne – tylko zamknięte; model prognoz uczony raz na dobę na '
                'danych sprzed tej doby (bot na żywo liczy go częściej), więc oceny mogą się nieco różnić od tych, '
                'które bot wysyłał naprawdę. Kupno po otwarciu następnej godziny, sprzedaż na zamknięciach '
                'godzinowych, z prowizją i poślizgiem. Godziny w UTC. Symulacja – nie realne wyniki i nie porada '
                'inwestycyjna; przeszłość nie gwarantuje przyszłości.</span>', unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 1. RYNEK
# ---------------------------------------------------------------------------
with tabs[0]:
    tfsel = st.radio("Interwał wykresu", list(dt.TIMEFRAMES), index=2, horizontal=True)
    if tfsel not in frames:
        st.warning("Brak danych dla tego interwału.")
    else:
        d = ind.add_all(frames[tfsel].df.drop(columns="closed")).tail(300)
        fig = make_subplots(rows=4, cols=1, shared_xaxes=True, row_heights=[0.55, 0.13, 0.16, 0.16],
                            vertical_spacing=0.02)
        fig.add_trace(go.Candlestick(x=d.index, open=d["open"], high=d["high"], low=d["low"], close=d["close"],
                                     name="ETH/USD", increasing_line_color=GREEN, decreasing_line_color=RED), 1, 1)
        for n, col in ((20, "#7ad7f0"), (50, "#c792ea"), (100, "#f78c6c"), (200, "#ffffff")):
            fig.add_trace(go.Scatter(x=d.index, y=d[f"ema{n}"], name=f"EMA{n}", line=dict(width=1, color=col)), 1, 1)
        fig.add_trace(go.Scatter(x=d.index, y=d["bb_up"], name="BB górna", line=dict(width=1, dash="dot", color=GREY)), 1, 1)
        fig.add_trace(go.Scatter(x=d.index, y=d["bb_lo"], name="BB dolna", line=dict(width=1, dash="dot", color=GREY),
                                 fill="tonexty", fillcolor="rgba(139,155,180,0.06)"), 1, 1)
        for lv, k in levels["supports"]:
            fig.add_hline(y=lv, line=dict(color=GREEN, dash="dash", width=1), row=1, col=1,
                          annotation_text=f"Wsparcie {lv:,.0f} (×{k})", annotation_font_color=GREEN)
        for lv, k in levels["resistances"]:
            fig.add_hline(y=lv, line=dict(color=RED, dash="dash", width=1), row=1, col=1,
                          annotation_text=f"Opór {lv:,.0f} (×{k})", annotation_font_color=RED)
        vcol = [GREEN if c >= o else RED for c, o in zip(d["close"], d["open"])]
        fig.add_trace(go.Bar(x=d.index, y=d["volume"], marker_color=vcol, name="Wolumen", showlegend=False), 2, 1)
        anom = d[d["vol_z"].abs() >= 2.5]
        fig.add_trace(go.Scatter(x=anom.index, y=anom["volume"], mode="markers", marker=dict(symbol="star", size=9, color=YELLOW),
                                 name="Anomalia wolumenu"), 2, 1)
        fig.add_trace(go.Scatter(x=d.index, y=d["rsi"], name="RSI", line=dict(color=YELLOW, width=1)), 3, 1)
        fig.add_hline(y=70, line=dict(color=RED, dash="dot", width=1), row=3, col=1)
        fig.add_hline(y=30, line=dict(color=GREEN, dash="dot", width=1), row=3, col=1)
        fig.add_trace(go.Bar(x=d.index, y=d["hist"], name="MACD hist",
                             marker_color=[GREEN if v >= 0 else RED for v in d["hist"].fillna(0)]), 4, 1)
        fig.add_trace(go.Scatter(x=d.index, y=d["macd"], name="MACD", line=dict(color="#7ad7f0", width=1)), 4, 1)
        fig.add_trace(go.Scatter(x=d.index, y=d["signal"], name="Sygnał", line=dict(color="#f78c6c", width=1)), 4, 1)
        fig.update_layout(template="plotly_dark", height=820, xaxis_rangeslider_visible=False,
                          margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h", y=1.03),
                          paper_bgcolor="#050b08", plot_bgcolor="#050b08",
                          title=f"ETH/USD {tfsel} · {frames[tfsel].source} · ostatnia świeca {d.index[-1]:%Y-%m-%d %H:%M} UTC")
        fig.update_yaxes(title_text="Cena", row=1, col=1)
        fig.update_yaxes(title_text="Wol.", row=2, col=1)
        fig.update_yaxes(title_text="RSI", row=3, col=1)
        fig.update_yaxes(title_text="MACD", row=4, col=1)
        st.plotly_chart(fig, width="stretch")

    st.markdown("#### Trend na wielu interwałach")
    tdf = pd.DataFrame(trend_rows)
    st.dataframe(tdf.style.format({"Cena": "{:,.2f}", "RSI": "{:.1f}", "ADX": "{:.1f}", "ATR %": "{:.2f}",
                                  "EMA20": "{:,.2f}", "EMA50": "{:,.2f}", "EMA200": "{:,.2f}"}, na_rep="—"),
                 width="stretch", hide_index=True)
    st.caption("Trend: ▲ wzrostowy / ▼ spadkowy / ◆ boczny – na podstawie położenia ceny względem EMA50/EMA200 i EMA20 vs EMA50; „silny” gdy ADX ≥ 25.")

    colA, colB = st.columns(2)
    with colA:
        st.markdown("#### Zmienność historyczna i ATR")
        vrows = []
        ppy = {"5m": 365 * 288, "15m": 365 * 96, "1h": 365 * 24, "4h": 365 * 6, "1D": 365, "1W": 52}
        for tf, f in frames.items():
            dd = ind.add_all(f.df.drop(columns="closed"), periods_per_year=ppy[tf])
            if len(dd) > 40:
                vrows.append({"Interwał": tf, "Zmienność hist. 30 świec (ann. %)": dd["hv"].iloc[-1],
                              "ATR %": dd["atr_pct"].iloc[-1], "Szer. Bollingera %": dd["bb_width"].iloc[-1] * 100})
        st.dataframe(pd.DataFrame(vrows).style.format("{:.2f}", subset=pd.IndexSlice[:, ["Zmienność hist. 30 świec (ann. %)", "ATR %", "Szer. Bollingera %"]]),
                     hide_index=True, width="stretch")
        st.caption(f"Percentyl obecnego ATR% (1h) w ostatnich 500 świecach: {atr_pctile:.0%}")
    with colB:
        st.markdown("#### Płynność (książka zleceń Kraken ETH/USD)")
        if book:
            st.markdown(
                f"Bid **{book['best_bid']:,.2f}** · Ask **{book['best_ask']:,.2f}** · Spread **{book['spread_bp']:.2f} bp**  \n"
                f"Głębokość ±0,5%: bid {book['bid_depth_usd_0.5']:,.0f} USD / ask {book['ask_depth_usd_0.5']:,.0f} USD  \n"
                f"Głębokość ±1%: bid {book['bid_depth_usd_1.0']:,.0f} USD / ask {book['ask_depth_usd_1.0']:,.0f} USD  \n"
                f"Nierównowaga (bid−ask)/suma: **{book['imbalance']:+.2f}**")
            st.caption("Głębokość dotyczy tylko jednej giełdy (Kraken) i widocznej części książki (200 poziomów).")
        else:
            st.warning("Brak danych książki zleceń.")

    colC, colD = st.columns(2)
    with colC:
        st.markdown("#### Wybicia i fałszywe wybicia (kanał Donchiana 20, 1h)")
        ev = ind.breakouts(frames["1h"].df[frames["1h"].df["closed"]])
        if ev:
            evdf = pd.DataFrame(ev)
            evdf["status"] = np.where(evdf["fałszywe"], "✖ FAŁSZYWE (powrót do kanału)",
                                      np.where(evdf["oczekuje"], "… oczekuje potwierdzenia", "✔ utrzymane"))
            st.dataframe(evdf[["czas", "kierunek", "poziom", "zamknięcie", "wolumen_z", "potwierdzone_wolumenem", "status"]],
                         hide_index=True, width="stretch")
        else:
            st.info("Brak wybić w ostatnich 10 świecach 1h.")
    with colD:
        st.markdown("#### Anomalie wolumenu (|z| ≥ 2,5, 1h)")
        va = ind.volume_anomalies(frames["1h"].df)
        if len(va):
            st.dataframe(va.style.format({"close": "{:,.2f}", "volume": "{:,.1f}", "vol_z": "{:+.2f}"}), width="stretch")
        else:
            st.info("Brak anomalii w ostatnich 50 świecach.")

    st.markdown("#### BTC i korelacja z ETH")
    if "1h" in btc and "1D" in btc:
        cr1 = ind.rolling_correlation(frames["1h"].df["close"], btc["1h"].df["close"], 168)
        crd = ind.rolling_correlation(frames["1D"].df["close"], btc["1D"].df["close"], 90)
        figc = make_subplots(rows=1, cols=2, subplot_titles=("Korelacja krocząca 7d (zwroty 1h)", "Korelacja krocząca 90d (zwroty 1D)"))
        figc.add_trace(go.Scatter(x=cr1.index, y=cr1, line=dict(color=YELLOW), name="7d/1h"), 1, 1)
        figc.add_trace(go.Scatter(x=crd.index, y=crd, line=dict(color="#7ad7f0"), name="90d/1D"), 1, 2)
        figc.update_layout(template="plotly_dark", height=300, paper_bgcolor="#050b08", plot_bgcolor="#050b08",
                           margin=dict(l=10, r=10, t=40, b=10), showlegend=False)
        st.plotly_chart(figc, width="stretch")
        r_eth = frames["1D"].df["close"].pct_change(30).iloc[-1] * 100
        r_btc = btc["1D"].df["close"].pct_change(30).iloc[-1] * 100
        st.caption(f"Zmiana 30d: ETH {r_eth:+.1f}% · BTC {r_btc:+.1f}% · ETH/BTC {price / float(bu) if bu else float('nan'):.5f}")
    if eth_usdt_1h is not None and len(eth_usdt_1h.df):
        basis = (eth_usdt_1h.df["close"].iloc[-1] / frames["1h"].df["close"].iloc[-1] - 1) * 100
        st.caption(f"ETH/USDT vs ETH/USD (Kraken, ostatnia świeca 1h): różnica {basis:+.3f}% – odzwierciedla kurs USDT/USD.")

# ---------------------------------------------------------------------------
# 2. PROGNOZY
# ---------------------------------------------------------------------------
with tabs[1]:
    st.markdown("Scenariusze są **rozłączne** i sumują się do **100%**: WZROST (zwrot > +próg), SPADEK (< −próg), "
                "KONSOLIDACJA (pomiędzy). Przedział = 10–90 percentyl z bootstrapu modelu (niepewność estymacji).")
    cols = st.columns(4)
    for col, (hz, r) in zip(cols, forecasts.items()):
        with col:
            st.markdown(f"### Horyzont {hz}")
            st.caption(f"Próg ±{r.threshold}% · dane {fc.HORIZONS[hz][0]} · h={fc.HORIZONS[hz][1]} świec")
            if not r.reliable:
                st.markdown(f'<div class="errbox"><b>Brak wiarygodnej prognozy</b><br>{r.reason}</div>', unsafe_allow_html=True)
                continue
            for i, (name, sym, cls) in enumerate([("WZROST", "▲", "up"), ("KONSOLIDACJA", "◆", "fl"), ("SPADEK", "▼", "dn")]):
                k = {"WZROST": 2, "KONSOLIDACJA": 1, "SPADEK": 0}[name]
                st.markdown(f'<span class="{cls}">{sym} {name}: {r.probs[k]:.0%}</span> '
                            f'<span class="muted">({r.lo[k]:.0%}–{r.hi[k]:.0%})</span>', unsafe_allow_html=True)
            st.caption(f"Suma: {r.probs.sum():.0%} · stan na zamknięcie świecy {r.as_of:%Y-%m-%d %H:%M} UTC · cena {r.price:,.2f}")
            m = r.metrics
            st.markdown(
                f'<span class="muted">Brier OOS: model {m["brier_model"]:.3f} · bazowy {m["brier_bazowy"]:.3f} · '
                f'skalibr. {m["brier_skalibrowany"]:.3f}<br>Skill vs bazowy: {m["skill_vs_bazowy"]:+.1%} · '
                f'waga modelu {m["waga_modelu"]:.2f}<br>Trafność kierunku: '
                f'{(format(m["trafnosc_kierunku"], ".0%") if np.isfinite(m["trafnosc_kierunku"]) else "— (model nie wskazał kierunku)")} '
                f'(n={m["n_kierunkowych"]}) · n OOS={m["n_oos"]}</span>', unsafe_allow_html=True)
            if r.reason:
                st.markdown(f'<div class="warnbox">⚠ {r.reason}</div>', unsafe_allow_html=True)

    rel = {hz: r for hz, r in forecasts.items() if r.reliable}
    if rel:
        figp = go.Figure()
        for k, name, colr in ((0, "SPADEK ▼", RED), (1, "KONSOLIDACJA ◆", YELLOW), (2, "WZROST ▲", GREEN)):
            figp.add_trace(go.Bar(x=list(rel), y=[r.probs[k] * 100 for r in rel.values()], name=name, marker_color=colr,
                                  text=[f"{r.probs[k]:.0%}" for r in rel.values()], textposition="inside",
                                  error_y=dict(type="data", symmetric=False,
                                               array=[(r.hi[k] - r.probs[k]) * 100 for r in rel.values()],
                                               arrayminus=[(r.probs[k] - r.lo[k]) * 100 for r in rel.values()])))
        figp.update_layout(barmode="group", template="plotly_dark", height=360, yaxis_title="Prawdopodobieństwo %",
                           paper_bgcolor="#050b08", plot_bgcolor="#050b08", margin=dict(l=10, r=10, t=30, b=10))
        st.plotly_chart(figp, width="stretch")

        st.markdown("#### Kalibracja out-of-sample (druga połowa walidacji walk-forward)")
        figk = go.Figure()
        figk.add_trace(go.Scatter(x=[0, 1], y=[0, 1], line=dict(color=GREY, dash="dash"), name="Idealna kalibracja"))
        for hz, r in rel.items():
            if r.calibration is not None and len(r.calibration):
                figk.add_trace(go.Scatter(x=r.calibration["przewidywane"], y=r.calibration["obserwowane"],
                                          mode="lines+markers", name=hz, text=r.calibration["n"]))
        figk.update_layout(template="plotly_dark", height=380, xaxis_title="Przewidywane prawdopodobieństwo",
                           yaxis_title="Obserwowana częstość", paper_bgcolor="#050b08", plot_bgcolor="#050b08")
        st.plotly_chart(figk, width="stretch")
    st.markdown('<div class="warnbox">Prognozy to statystyczne oceny modelu na podstawie historii cen. Rynek kryptowalut '
                'jest w dużej mierze nieprzewidywalny; nawet dobrze skalibrowany model zwykle tylko nieznacznie '
                'przewyższa rozkład historyczny. To nie jest porada inwestycyjna.</div>', unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 3. RYZYKO I SCENARIUSZE
# ---------------------------------------------------------------------------
with tabs[2]:
    g1, g2 = st.columns(2)
    for col, name, score, comps in ((g1, "LONG ▲", risk.score_long, risk.components_long),
                                    (g2, "SHORT ▼", risk.score_short, risk.components_short)):
        with col:
            lvl = "NISKI" if score < 35 else ("UMIARKOWANY" if score < 55 else "WYSOKI")
            gcol = GREEN if score < 35 else (YELLOW if score < 55 else RED)
            fg = go.Figure(go.Indicator(mode="gauge+number", value=score, title={"text": f"Risk Score {name} – {lvl}"},
                                        gauge={"axis": {"range": [0, 100]}, "bar": {"color": gcol},
                                               "steps": [{"range": [0, 35], "color": "#0b2a1b"},
                                                         {"range": [35, 55], "color": "#2a2208"},
                                                         {"range": [55, 100], "color": "#2a0b12"}]}))
            fg.update_layout(template="plotly_dark", height=250, paper_bgcolor="#050b08", margin=dict(l=20, r=20, t=50, b=10))
            st.plotly_chart(fg, width="stretch")
            cd = pd.DataFrame([{"Składnik": k, "Wartość 0–1": v, "Waga": rk.WEIGHTS[k], "Wkład (pkt)": 100 * v * rk.WEIGHTS[k]}
                               for k, v in comps.items()])
            st.dataframe(cd.style.format({"Wartość 0–1": "{:.2f}", "Waga": "{:.0%}", "Wkład (pkt)": "{:.1f}"}),
                         hide_index=True, width="stretch")
            key = name.split()[0]
            st.markdown("**✔ ZA:**\n" + "\n".join(f"- {x}" for x in risk.pros[key]) if risk.pros[key] else "**✔ ZA:** brak")
            st.markdown("**✖ PRZECIW:**\n" + "\n".join(f"- {x}" for x in risk.cons[key]) if risk.cons[key] else "**✖ PRZECIW:** brak")
    st.caption("Risk Score to ocena modelu (ważona suma czynników), a nie prawdopodobieństwo straty. Metoda opisana w zakładce Metodologia.")

    st.markdown("### Scenariusze transakcji (hipotetyczne)")
    for sc in (sc_long, sc_short):
        sizing = rk.position_size(CAP_USD, S["risk_pct"], sc["wejście"], sc["stop_loss"], COSTS, atr_now)
        qty = sizing.get("ilość_ETH", 0.0)
        scq = rk.trade_scenario(sc["kierunek"], price, atr_now, levels, COSTS, qty, last1h["ema20"], last1h["ema50"])
        icon = "▲" if sc["kierunek"] == "LONG" else "▼"
        with st.expander(f"{icon} Scenariusz {sc['kierunek']} – wejście {scq['wejście']:,.2f}, SL {scq['stop_loss']:,.2f}, "
                         f"ilość {qty:.4f} ETH", expanded=(sc["kierunek"] == risk.decision)):
            st.markdown(f"- **Wejście:** {scq['wejście']:,.2f} (cena bieżąca)  \n"
                        f"- **Warunek potwierdzenia:** {scq['potwierdzenie']}  \n"
                        f"- **Stop Loss:** {scq['stop_loss']:,.2f} – {scq['metoda_SL']}  \n"
                        f"- **Unieważnienie:** {scq['unieważnienie']}  \n"
                        f"- **Trailing stop:** {scq['trailing']}  \n"
                        f"- **R/R do najbliższego poziomu S/R:** {scq['rr_do_poziomu']:.2f}" if np.isfinite(scq['rr_do_poziomu']) else
                        f"- **Wejście:** {scq['wejście']:,.2f}  \n- **Potwierdzenie:** {scq['potwierdzenie']}  \n"
                        f"- **Stop Loss:** {scq['stop_loss']:,.2f}  \n- **Unieważnienie:** {scq['unieważnienie']}  \n- **Trailing:** {scq['trailing']}")
            st.dataframe(scq["tabela"].style.format({"cena": "{:,.2f}", "zmiana_%": "{:+.2f}", "wynik_brutto_USDT": "{:+,.2f}",
                                                     "koszty_USDT": "{:,.2f}", "wynik_netto_USDT": "{:+,.2f}",
                                                     "wynik_netto_%": "{:+.2f}", "R/R_netto": "{:+.2f}"}),
                         hide_index=True, width="stretch")
            st.caption(f"Koszty: prowizja {COSTS.fee_pct:.2f}%/stronę + ½ spreadu ({COSTS.spread_bp:.2f} bp) + poślizg "
                       f"{COSTS.slippage_bp:.1f} bp/stronę = {COSTS.per_side * 100:.3f}% na stronę. Ilość wg kalkulatora "
                       f"(kapitał {cap_txt()}, ryzyko {S['risk_pct']}%).")
            if sc["kierunek"] == "SHORT":
                st.markdown('<div class="warnbox">SHORT wymaga instrumentu umożliwiającego krótką sprzedaż '
                            '(zwykle z depozytem/dźwignią). Aplikacja zakłada handel bez dźwigni – scenariusz poglądowy.</div>',
                            unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 4. KALKULATOR
# ---------------------------------------------------------------------------
with tabs[3]:
    st.markdown("### 🧮 Kalkulator wielkości pozycji (bez dźwigni)")
    k1, k2, k3 = st.columns(3)
    side = k1.radio("Kierunek", ["LONG", "SHORT"], horizontal=True)
    sc_def = sc_long if side == "LONG" else sc_short
    _ccy = S.get("capital_ccy", "USD")
    cap_in = k1.number_input(f"Kapitał ({'zł' if _ccy == 'PLN' else 'USD/USDT'})", 10.0, 1e9, float(S["capital"]),
                             100.0, key="calc_cap")
    cap = cap_in / FX.rate if (_ccy == "PLN" and FX.ok) else cap_in
    rp = k1.slider("Ryzyko (%)", 0.1, 3.0, float(S["risk_pct"]), 0.1, key="calc_rp")
    entry = k2.number_input("Cena wejścia", 1.0, 1e6, float(round(price, 2)), 1.0)
    stop = k2.number_input("Stop Loss", 1.0, 1e6, float(round(sc_def["stop_loss"], 2)), 1.0)
    if (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
        k2.error("SL musi być poniżej wejścia dla LONG i powyżej dla SHORT.")
    ps = rk.position_size(cap, rp, entry, stop, COSTS, atr_now)
    with k3:
        if "błąd" in ps:
            st.error(ps["błąd"])
        else:
            st.metric("Ilość ETH", f"{ps['ilość_ETH']:.5f}")
            st.metric("Wartość pozycji", f"{ps['wartość_pozycji_USDT']:,.2f} USDT", f"{ps['udział_kapitału_%']:.1f}% kapitału", delta_color="off")
            if FX.ok:
                st.caption(fxm.pln(ps["wartość_pozycji_USDT"], FX))
            st.metric("Maksymalna strata (z kosztami)", f"{ps['maks_strata_USDT']:,.2f} USDT", f"{ps['maks_strata_%_kapitału']:.2f}% kapitału", delta_color="inverse")
            if FX.ok:
                st.caption(fxm.pln(ps["maks_strata_USDT"], FX))
    if "błąd" not in ps:
        st.caption(f"Dystans SL: {ps['dystans_SL_%']:.2f}% · koszty na stronę: {COSTS.per_side * 100:.3f}%")
        if ps["ograniczono_brak_dźwigni"]:
            st.markdown('<div class="warnbox">⚠ Pozycja ograniczona do 100% kapitału (brak dźwigni) – faktyczne ryzyko jest niższe od docelowego.</div>', unsafe_allow_html=True)
        msgs = [f"⚠ LUKA CENOWA: przy luce 1×ATR ({atr_now:,.2f}) przez Stop Loss strata wyniesie ok. "
                f"{ps['strata_przy_luce_1ATR_USDT']:,.2f} USDT ({ps['strata_przy_luce_1ATR_%']:.2f}% kapitału). "
                "Stop Loss nie gwarantuje ceny wykonania."]
        if bids is not None:
            slip = dt.estimate_slippage_bp(bids, asks, ps["wartość_pozycji_USDT"], "buy" if side == "LONG" else "sell")
            msgs.append(f"Szacowany poślizg wejścia z książki Kraken dla {ps['wartość_pozycji_USDT']:,.0f} USD: "
                        f"{slip:.2f} bp" + (" (powyżej założonego!)" if np.isfinite(slip) and slip > S['slip_bp'] else ""))
        st.markdown('<div class="warnbox">' + "<br>".join(msgs) + "</div>", unsafe_allow_html=True)

    st.markdown("### Otwarte pozycje (ręcznie wprowadzone, tylko do kontroli ryzyka i alertów SL/TP)")
    pos_df = pd.DataFrame(positions or [], columns=["id", "kierunek", "wejście", "SL", "TP1", "TP2", "TP3", "ilość_ETH"])
    edited = st.data_editor(pos_df, num_rows="dynamic", width="stretch", key="pos_editor",
                            column_config={"kierunek": st.column_config.SelectboxColumn(options=["LONG", "SHORT"])})
    if st.button("💾 Zapisz pozycje"):
        recs = edited.dropna(how="all").to_dict("records")
        POS_PATH.write_text(json.dumps(recs, ensure_ascii=False, default=str), encoding="utf-8")
        st.success("Zapisano pozycje lokalnie (data/positions.json).")
    opr = rk.open_positions_risk(edited.dropna(how="all").to_dict("records"), cap, COSTS)
    tr_ = opr["łączne_ryzyko_%"]
    st.metric("Łączne ryzyko otwartych pozycji", f"{opr['łączne_ryzyko_USDT']:,.2f} USDT",
              f"{tr_:.2f}% kapitału" if np.isfinite(tr_) else None, delta_color="off")
    if np.isfinite(tr_) and tr_ > 3:
        st.markdown('<div class="warnbox">⚠ Łączne ryzyko przekracza 3% kapitału.</div>', unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 5. WERYFIKACJA I BACKTEST
# ---------------------------------------------------------------------------
with tabs[4]:
    st.markdown('<div class="warnbox">🧪 SYMULACJA HISTORYCZNA – wyniki backtestu nie są realnymi wynikami inwestycyjnymi '
                'i nie gwarantują przyszłych rezultatów.</div>', unsafe_allow_html=True)
    hz_bt = st.selectbox("Horyzont modelu do backtestu", list(fc.HORIZONS), index=1)
    r_bt = forecasts[hz_bt]
    tf_bt, h_bt, _ = fc.HORIZONS[hz_bt]
    if not r_bt.reliable or r_bt.oos is None:
        st.markdown(f'<div class="errbox">Brak wiarygodnej prognozy dla {hz_bt} – backtest niedostępny. {r_bt.reason}</div>', unsafe_allow_html=True)
    else:
        res_bt = bt.run_all(hist_status[tf_bt][0].df, r_bt.oos, h_bt, COSTS, edge=S["edge"], allow_short=S["allow_short"])
        if "błąd" in res_bt:
            st.warning(res_bt["błąd"])
        else:
            a, b = res_bt["okres"]
            st.markdown(f"Okres out-of-sample: **{a:%Y-%m-%d} → {b:%Y-%m-%d}** · świece {tf_bt} · wejście po otwarciu "
                        f"kolejnej świecy, wyjście po {h_bt} świecach lub SL 2×ATR · koszty {COSTS.per_side * 100:.3f}%/stronę")
            st.dataframe(res_bt["tabela"].style.format({"zwrot_%": "{:+.2f}", "max_drawdown_%": "{:.2f}", "profit_factor": "{:.2f}",
                                                        "trafność_%": "{:.1f}", "średnia_transakcja_%": "{:+.3f}"}, na_rep="—"),
                         hide_index=True, width="stretch")
            fe = go.Figure()
            for name, eq in res_bt["equity"].items():
                fe.add_trace(go.Scatter(x=eq.index, y=eq.values, name=name))
            fe.update_layout(template="plotly_dark", height=360, yaxis_title="Kapitał (start = 1)",
                             paper_bgcolor="#050b08", plot_bgcolor="#050b08", title="Krzywe kapitału (symulacja)")
            st.plotly_chart(fe, width="stretch")
            with st.expander("Transakcje modelu (symulacja)"):
                st.dataframe(res_bt["transakcje_model"], width="stretch")

    st.markdown("### 📒 Dziennik prognoz na żywo (rozliczane po upływie horyzontu)")
    log = flog.load()
    ev_ = flog.evaluate(log) if len(log) else {"n": 0}
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Zapisanych prognoz", len(log))
    m2.metric("Rozliczonych", ev_["n"])
    if ev_["n"]:
        m3.metric("Brier (niżej = lepiej)", f"{ev_['brier']:.3f}", f"jednostajny {ev_['brier_jednostajny']:.3f}", delta_color="off")
        m4.metric("Trafność kierunku", f"{ev_['trafność_kierunku_%']:.0f}%" if np.isfinite(ev_["trafność_kierunku_%"]) else "—",
                  f"n={ev_['n_kierunkowych']}", delta_color="off")
        if len(ev_["kalibracja"]):
            st.dataframe(ev_["kalibracja"], hide_index=True)
        st.dataframe(ev_["per_horyzont"], width="stretch")
    else:
        st.info("Brak rozliczonych prognoz – pierwsze wyniki pojawią się po upływie horyzontów (najwcześniej ~1–2 h). "
                "Aplikacja musi być uruchomiona, aby zapisywać i rozliczać prognozy.")
    if len(log):
        st.dataframe(log.sort_values("zapisano", ascending=False).head(200), width="stretch", hide_index=True)

# ---------------------------------------------------------------------------
# 6. ALERTY
# ---------------------------------------------------------------------------
with tabs[5]:
    st.markdown("### 🔔 Alerty w aplikacji")
    st.caption("Reguły: gwałtowny ruch (15 min), przebicie wsparć/oporów i Twoich poziomów, zmiana trendu na interwale, "
               "skok zmienności (ATR vs mediana), osiągnięcie SL/TP zapisanych pozycji, zmiana oceny ryzyka. "
               "Deduplikacja: ten sam alert maks. raz na 30 min. Kanał Telegram przygotowany w kodzie (eth/alerts.py), domyślnie wyłączony.")
    hist = al.load_history()
    if hist:
        hdf = pd.DataFrame(hist)
        hdf["czas"] = pd.to_datetime(hdf["ts"], unit="s").dt.tz_localize("UTC").dt.tz_convert(None)
        hdf["czas"] = [ts_local(x) for x in hdf["ts"]]
        icon = {"KRYTYCZNE": "🔴 KRYTYCZNE", "UWAGA": "🟡 UWAGA", "INFO": "🔵 INFO"}
        hdf["poziom"] = hdf["severity"].map(icon)
        st.dataframe(hdf[["czas", "poziom", "kind", "message"]].rename(columns={"kind": "typ", "message": "treść"}),
                     hide_index=True, width="stretch")
    else:
        st.info("Brak alertów. Silnik alertów działa przy każdym odświeżeniu danych.")

# ---------------------------------------------------------------------------
# 7. METODOLOGIA
# ---------------------------------------------------------------------------
with tabs[6]:
    st.markdown("### Prognozy")
    st.code(fc.__doc__, language=None)
    st.markdown("### Risk Score")
    st.code(rk.__doc__, language=None)
    st.markdown("### Backtest")
    st.code(bt.__doc__, language=None)
    st.markdown("""
### Dane
* Kraken (publiczne REST): ticker, świece OHLC (do 720 świec na interwał), książka zleceń. Limit: ~1 zapytanie/s – aplikacja wymusza odstęp 1,1 s.
* Coinbase Exchange (publiczne REST): dłuższa historia 1h/1D do uczenia modeli (stronicowanie po 300 świec), dane zapasowe, kontrola krzyżowa ceny.
* Każde pobranie jest walidowane (puste wartości, spójność high/low, luki, aktualność). Jeśli API nie odpowiada, pokazywane są ostatnie poprawne dane z dysku **z ostrzeżeniem**; aplikacja nigdy nie tworzy cen.
* Niezamknięta (bieżąca) świeca nie jest używana w modelach ani w dzienniku prognoz.

### Ograniczenia
* Modele bazują wyłącznie na historii cen/wolumenu jednej giełdy; nie uwzględniają wiadomości, danych on-chain, rynku instrumentów pochodnych.
* Krótkie horyzonty (1h) są zdominowane przez szum – przewaga nad modelem bazowym jest zwykle bliska zeru.
* Horyzont 7d ma mało niezależnych obserwacji – szerokie przedziały niepewności.
* Wsparcia/opory z pivotów są przybliżeniem; wybicia oceniane na zamknięciach świec.
""")

st.markdown(f'<span class="muted">Wygenerowano {datetime.now():%Y-%m-%d %H:%M:%S} (czas lokalny) · ETH Intelligence Terminal 1.0 · tylko odczyt danych publicznych</span>', unsafe_allow_html=True)
