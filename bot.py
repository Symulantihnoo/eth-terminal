"""ETH Terminal – bot powiadomień (Telegram + powiadomienia Windows).

Co robi:
* co kilka minut liczy tę samą analizę co aplikacja (eth/engine.py),
* wysyła powiadomienie, gdy asystent zmieni ocenę wejścia (np. na „WARUNKI SPRZYJAJĄ KUPNU”) – z planem:
  ilość, stop loss, TP1–TP3, maks. strata, poziom ryzyka,
* powiadamia o stop loss / take profit Twoich zapisanych pozycji, gwałtownych ruchach, zmianie trendu i ryzyka,
* raz dziennie wysyła krótkie podsumowanie,
* odpowiada na komendy w Telegramie: /status, /plan, /ryzyko, /pomoc (tylko z Twojego czatu).

Bot NIE składa zleceń, NIE ma dostępu do giełdy ani pieniędzy. Wszystko to oceny modelu, nie porada inwestycyjna.
Uruchomienie: skrót „ETH Bot - start” albo  .venv\\Scripts\\pythonw.exe bot.py
"""
from __future__ import annotations

import html
import json
import logging
import os
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from eth import alerts as al  # noqa: E402
from eth import chat as ch  # noqa: E402
from eth import dip as dipm  # noqa: E402
from eth import indicators as ind  # noqa: E402
from eth import engine as eng  # noqa: E402
from eth import fx as fxm  # noqa: E402
from eth import paper as pp  # noqa: E402
from eth import simple as sp  # noqa: E402
from eth.data import DATA_DIR  # noqa: E402

STATE_PATH = DATA_DIR / "bot_state.json"
STATUS_PATH = DATA_DIR / "bot_status.json"
SETTINGS_PATH = DATA_DIR / "settings.json"
POS_PATH = DATA_DIR / "positions.json"
LOCK_PORT = 8519
CLOUD = bool(os.environ.get("ETH_CLOUD"))  # tryb chmury (GitHub Actions): jeden cykl na uruchomienie

DEFAULT_SETTINGS = {"thr_1h": 0.5, "thr_4h": 1.0, "thr_24h": 2.5, "thr_7d": 5.0, "fee_pct": 0.40, "slip_bp": 5.0,
                    "capital": 10000.0, "risk_pct": 1.0, "move_pct": 1.5, "vol_mult": 1.8, "user_levels": ""}
DEFAULT_BOT = {"interval_s": 60, "confirm_cycles": 2, "daily_hour": 9, "windows_toasts": True,
               "telegram_enabled": True}
DISCLAIMER = "<i>Ocena modelu na danych historycznych – nie porada inwestycyjna. Bot niczego nie kupuje ani nie sprzedaje.</i>"

log = logging.getLogger("bot")


# ---------------------------------------------------------------------------
def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(p)


FX: fxm.FxRate | None = None  # kurs USD/PLN odświeżany co cykl


def u(x: float, dec: int = 0) -> str:
    """Kwota w USD z odpowiednikiem w PLN: '1 790 $ (≈ 7 194 zł)'."""
    return fxm.usd_pln(x, FX, dec)


def load_settings() -> dict:
    s = {**DEFAULT_SETTINGS, **_read_json(SETTINGS_PATH, {})}
    if os.environ.get("ETH_SETTINGS"):  # chmura: ustawienia (np. kapitał) z ukrytego sekretu GitHuba
        try:
            s.update(json.loads(os.environ["ETH_SETTINGS"]))
        except ValueError:
            log.warning("ETH_SETTINGS: niepoprawny JSON – używam domyślnych")
    # kapitał wpisany w PLN -> USD do obliczeń (po aktualnym kursie)
    if s.get("capital_ccy") == "PLN" and FX is not None and FX.ok:
        s["capital_usd"] = s["capital"] / FX.rate
        s["capital_txt"] = f"{s['capital']:,.0f} zł".replace(",", " ")
    else:
        s["capital_usd"] = s["capital"]
        s["capital_txt"] = fxm.usd_pln(s["capital"], FX)
    return s


def load_bot_cfg() -> dict:
    cfg = {**DEFAULT_BOT, **al.load_bot_config()}
    if CLOUD:  # uruchomienia co 5–15 min: zmiana oceny potwierdzana od razu, bez powiadomień Windows
        cfg.update(confirm_cycles=1, windows_toasts=False)
    return cfg


def _num(tok: str):
    """'7300' / '7 300' / '7300,50' / '0.5' -> float; inaczej None."""
    t = str(tok).replace("zł", "").replace("zl", "").replace("$", "").replace(" ", "").replace(",", ".")
    try:
        v = float(t)
        return v if v > 0 else None
    except ValueError:
        return None


def esc(s) -> str:
    return html.escape(str(s), quote=False)


# ---------------------------------------------------------------------------
# Treść wiadomości
# ---------------------------------------------------------------------------
def fmt_plan(s: eng.Snapshot, settings: dict) -> str:
    sc, sz = s.scenario_long, s.sizing
    if not sc or "ilość_ETH" not in sz:
        return "Brak planu (za mało danych)."
    tp = sc["tp"]
    return (f"🧭 <b>Plan, jeśli kupujesz</b> (kapitał {settings.get('capital_txt') or u(settings['capital'])}, ryzyko {settings['risk_pct']:.1f}%):\n"
            f"1. Kup najwyżej <b>{sz['ilość_ETH']:.4f} ETH</b> (≈ {u(sz['wartość_pozycji_USDT'])})\n"
            f"2. Od razu ustaw <b>stop loss {u(sc['stop_loss'], 2)}</b>\n"
            f"3. Sprzedaj 1/3 przy <b>TP1 {u(tp[0], 2)}</b> i przesuń SL na cenę zakupu\n"
            f"4. Sprzedaj 1/3 przy <b>TP2 {u(tp[1], 2)}</b>\n"
            f"5. Resztę przy <b>TP3 {u(tp[2], 2)}</b>\n"
            f"Maks. planowana strata: <b>{u(sz['maks_strata_USDT'])}</b> (z opłatami). "
            f"Przy nagłym skoku ceny może być większa.")


def fmt_risk(s: eng.Snapshot) -> str:
    a = s.asst
    return (f"⚠️ <b>Ryzyko: {a['risk_word']}</b>\n"
            f"Typowy dzienny ruch: ±{a['atr_d_pct']:.1f}% · najgorszy dzień (90 dni): {a['worst_d']:+.1f}% · "
            f"największy spadek od szczytu (90 dni): {a['dd90']:.1f}%\n"
            f"Risk Score (ocena modelu, nie szansa straty): kupno {s.risk.score_long:.0f}/100")


def fmt_conditions(s: eng.Snapshot) -> str:
    return "\n".join(f"{'✅' if ok else '❌'} {esc(txt)}" for ok, txt, _ in s.asst["conds"])


def fmt_status(s: eng.Snapshot, settings: dict) -> str:
    a = s.asst
    pr = a.get("probs_ref")
    probs = (f"\n📊 Historycznie w ciągu {a['src_h']}: ▲ {pr[2]:.0%} · ◆ {pr[1]:.0%} · ▼ {pr[0]:.0%}" if pr is not None else "")
    trend = ", ".join(f"{k}: {esc(v)}" for k, v in s.trend_labels.items() if k in ("1h", "4h", "1D"))
    data = "" if s.data_ok else "\n⚠️ <b>Dane mogą być nieaktualne – nie podejmuj decyzji.</b>"
    return (f"📟 <b>ETH {u(s.price, 2)}</b> ({s.chg24:+.2f}% / 24h) · "
            f"analiza z {datetime.fromtimestamp(s.time):%H:%M:%S}\n"
            f"<b>{esc(a['verdict'])}</b>\nOcena okazji wg modelu: <b>{a['overall']:.0f}%</b> "
            f"({a['n_ok']} z {len(a['conds'])} warunków){probs}\nTrend: {trend}{data}\n\n{DISCLAIMER}")


def fmt_entry_signal(s: eng.Snapshot, settings: dict) -> str:
    return (f"🟢 <b>SYGNAŁ: WARUNKI SPRZYJAJĄ KUPNU</b> (ocena modelu)\n"
            f"ETH: <b>{u(s.price, 2)}</b> · ocena okazji {s.asst['overall']:.0f}%\n\n"
            f"{fmt_conditions(s)}\n\n{fmt_plan(s, settings)}\n\n{fmt_risk(s)}\n\n{DISCLAIMER}")


def fmt_exit_signal(s: eng.Snapshot, new_code: str) -> str:
    return (f"🟠 <b>WARUNKI WEJŚCIA PRZESTAŁY BYĆ SPEŁNIONE</b>\n"
            f"Nowa ocena: <b>{esc(eng.VERDICTS[new_code][0])}</b> · ETH {u(s.price, 2)}\n"
            f"Jeśli jeszcze nie kupiłeś(-aś) – nie kupuj teraz. Jeśli masz pozycję – trzymaj się swojego stop lossa "
            f"i rozważ zabezpieczenie zysku.\n\n{fmt_risk(s)}\n\n{DISCLAIMER}")


def fmt_daily(s: eng.Snapshot, settings: dict) -> str:
    missing = [(t, n) for ok, t, n in s.asst["conds"] if not ok]
    watch = "\n".join(f"➜ {esc(n)}" for _, n in missing[:3]) or "Wszystkie warunki spełnione."
    return (f"☀️ <b>Podsumowanie dnia – {datetime.now():%d.%m.%Y}</b>\n\n{fmt_status(s, settings).split(chr(10) + chr(10))[0]}\n\n"
            f"⏳ <b>Na co czekać:</b>\n{watch}\n\n{fmt_risk(s)}\n\n{DISCLAIMER}")


def fmt_hold_new(h: dict) -> str:
    m = lambda x: sp.money(x, h["ccy"])  # noqa: E731
    goals = "\n".join(f"🎯 Cel {i + 1}: <b>{m(t)}</b> – {sp.target_label(h, i)}" for i, t in enumerate(h["tp"]))
    return (f"📌 <b>Pilnuję Twojego zakupu ETH</b> po <b>{m(h['buy'])}</b>"
            f" ({'plan długoterminowy' if h.get('mode') == 'long' else 'plan krótkoterminowy'})\n\n"
            f"🛑 Stop loss: <b>{m(h['sl'])}</b> (−{h['sl_pct']:.0f}%) – ustaw go od razu na giełdzie\n{goals}\n"
            f"🛡️ Po 1. celu: sprzedaj resztę, gdy cena spadnie o {h.get('trail_pct', 0):.0f}% od szczytu\n\n"
            f"Sam napiszę, gdy cena zbliży się do celu (żebyś ustawił(a) zlecenie) i gdy przyjdzie czas sprzedać. "
            f"Nie musisz nic sprawdzać.\n\n{DISCLAIMER}")


def fmt_hold_stage(h: dict, ev: dict, stage: str) -> str:
    m = lambda x: sp.money(x, h["ccy"])  # noqa: E731
    amt = f" ({'+' if ev['pnl_amt'] >= 0 else '−'}{m(abs(ev['pnl_amt']))})" if ev.get("pnl_amt") is not None else ""
    last = f"TP{len(h['tp'])}"
    nxt = ""
    if stage.startswith("TP") and stage != last:
        nxt = f"\n🛡️ Resztę chroni stop: <b>{m(ev['stop'])}</b> – przesuń tam stop loss na giełdzie."
    elif stage in ("SL", "TRAIL", last):
        nxt = "\nPo sprzedaży kliknij w programie (zakładka „Prosta”): „Sprzedałem – usuń”."
    return (f"<b>{esc(sp.stage_title(h, stage))}</b>\n\n{esc(sp.stage_text(h, stage))}\n\n"
            f"Kupiłeś(-aś) po {m(h['buy'])} · teraz <b>{m(ev['price'])}</b>\n"
            f"Wynik: <b>{ev['pnl_pct']:+.2f}%{amt}</b> (po opłatach){nxt}\n\n{DISCLAIMER}")


HELP = ("🤖 <b>ETH Bot</b>\n<b>Powiadomienia przychodzą same</b> – nie musisz nic pisać: zbliżająca się okazja, "
        "sygnał wejścia z planem, utrata warunków (wyjście), SL/TP Twoich pozycji, gwałtowne ruchy, zmiana ryzyka "
        "i poranne podsumowanie.\n\n💬 <b>Możesz też po prostu napisać pytanie</b>, np. „czy warto teraz kupić?”, "
        "„kiedy sprzedać mój ETH?”, „co to jest stop loss?” – odpowiem na podstawie aktualnych danych programu.\n\n"
        "Twój zakup (bot powie, kiedy sprzedać):\n/kupilem 7300 – zapisz cenę zakupu 1 ETH (zł; „usd” dla $)\n"
        "/cele 10000 15000 18000 – Twoje ceny sprzedaży\n/moj – jak stoi Twój zakup\n/sprzedalem – usuń zakup\n\n"
        "Komendy:\n/status – aktualna ocena\n/plan – plan wejścia i wyjścia\n/ryzyko – jak ryzykowne jest teraz kupno\n"
        "/warunki – lista warunków\n/wstecz – kiedy bot by wszedł w ostatnich 10 dniach (symulacja)\n"
        "/dolki wl | wyl – 🎣 łowca dołków (tryb ryzykowny, domyślnie wyłączony)\n"
        "/nowy – zacznij rozmowę od nowa")


# ---------------------------------------------------------------------------
class Bot:
    def __init__(self):
        self.cfg = load_bot_cfg()
        self.tg = al.TelegramNotifier(enabled=bool(self.cfg.get("telegram_enabled", True)))
        self.toast = al.WindowsToastNotifier(enabled=bool(self.cfg.get("windows_toasts", True)))
        self.state = _read_json(STATE_PATH, {})
        self.analyzer = eng.Analyzer()
        self.alert_engine = al.AlertEngine(notifiers=[_Fanout(self)], state_path=DATA_DIR / "bot_alerts_state.json",
                                           cooldown_s=3600)
        self.last: eng.Snapshot | None = None

    # -- wysyłka ------------------------------------------------------------
    def notify(self, text: str, important: bool = False, toast_title: str = "ETH Terminal") -> None:
        sent = False
        try:
            sent = self.tg.send_text(text)
        except Exception as exc:  # noqa: BLE001
            log.warning("Telegram: %s", exc)
        if (important or not sent) and self.toast.enabled:
            plain = html.unescape(text.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", ""))
            try:
                self.toast.send_text(toast_title, plain.split("\n\n")[0][:350])
            except Exception as exc:  # noqa: BLE001
                log.warning("Toast: %s", exc)
        log.info("powiadomienie (telegram=%s): %s", sent, text.split("\n")[0])

    # -- komendy Telegram ---------------------------------------------------
    def poll_commands(self, wait_s: int = 0) -> None:
        """Odbiera wiadomości z Telegrama. wait_s > 0 = „długie odpytywanie”: Telegram odpowiada od razu,
        gdy przyjdzie wiadomość – dzięki temu czat odpisuje w kilka sekund."""
        if not self.tg.enabled:
            if wait_s:
                time.sleep(wait_s)
            return
        import requests
        try:
            r = requests.get(f"https://api.telegram.org/bot{self.tg.token}/getUpdates",
                             params={"offset": self.state.get("tg_offset", 0), "timeout": int(wait_s)},
                             timeout=wait_s + 15)
            updates = r.json().get("result", []) if r.ok else []
        except Exception as exc:  # noqa: BLE001
            log.warning("getUpdates: %s", exc)
            return
        for u in updates:
            self.state["tg_offset"] = u["update_id"] + 1
            msg = u.get("message") or {}
            if str(msg.get("chat", {}).get("id")) != self.tg.chat_id:
                continue  # tylko Twój czat
            text = (msg.get("text") or "").strip()
            if not text:
                continue
            _write_json(STATE_PATH, self.state)  # offset zapisany przed (dłuższą) odpowiedzią
            if text.startswith("/"):
                for line in [ln.strip() for ln in text.splitlines() if ln.strip().startswith("/")]:
                    self.handle_command(line.split()[0].split("@")[0].lower(), line)  # kilka komend w 1 wiadomości
            else:
                self.handle_chat(text)
        _write_json(STATE_PATH, self.state)

    # -- czat (pytania zwykłym językiem) -------------------------------------
    def _typing(self) -> None:
        import requests
        try:
            requests.post(f"https://api.telegram.org/bot{self.tg.token}/sendChatAction",
                          data={"chat_id": self.tg.chat_id, "action": "typing"}, timeout=5)
        except Exception:  # noqa: BLE001
            pass

    def chat_context(self) -> str:
        s, settings = self.last, load_settings()
        hold, hold_ev = sp.load_hold(), None
        rate = FX.rate if (FX is not None and FX.ok) else None
        if hold:
            hold_ev = sp.evaluate(hold, s.price, sp.peak_since(s.h1, hold["bought_at"], s.price), rate, s.trend_scores)
        acc = pp.load()
        return ch.build_context(s, settings, FX, hold, hold_ev, acc, pp.stats(acc, s.price) if acc else None)

    def handle_chat(self, text: str) -> None:
        s = self.last
        if s is None or not s.ok:
            self.tg.send_text("⏳ Analiza jeszcze się liczy albo dane są niedostępne. Spróbuj za chwilę.")
            return
        cfg = ch.load_ai_config()
        if ch.ai_enabled(cfg):
            if getattr(self, "ai", None) is None or self.ai.cfg.get("api_key") != cfg.get("api_key"):
                self.ai = ch.ChatAI(cfg)
            self._typing()
            try:
                answer = self.ai.ask(text, self.chat_context())
            except Exception as exc:  # noqa: BLE001
                log.exception("czat AI")
                answer = f"Coś poszło nie tak przy odpowiedzi ({type(exc).__name__}). Spróbuj ponownie."
            self.tg.send_text(ch.tg_html(answer) + "\n\n<i>Odpowiedź AI na podstawie danych programu – "
                                                   "nie porada inwestycyjna.</i>")
            return
        # bez klucza AI – proste odpowiedzi
        intent = ch.simple_intent(text)
        settings = load_settings()
        if intent == "hold":
            hold = sp.load_hold()
            if hold is None:
                self.tg.send_text("Nie masz zapisanego zakupu. Wpisz go w programie: zakładka „✋ PROSTA”.")
            else:
                rate = FX.rate if (FX is not None and FX.ok) else None
                ev = sp.evaluate(hold, s.price, sp.peak_since(s.h1, hold["bought_at"], s.price), rate, s.trend_scores)
                self.tg.send_text(fmt_hold_stage(hold, ev, ev["stage"]) if ev["price"] is not None
                                  else "Brak kursu złotówki – spróbuj za chwilę.")
        elif intent == "risk":
            self.tg.send_text(f"{fmt_risk(s)}\n\n{DISCLAIMER}")
        elif intent == "plan":
            self.tg.send_text(f"{fmt_plan(s, settings)}\n\n{DISCLAIMER}")
        elif intent == "conds":
            self.tg.send_text(f"<b>{esc(s.asst['verdict'])}</b>\n{fmt_conditions(s)}")
        elif intent == "status":
            self.tg.send_text(fmt_status(s, settings))
        else:
            self.tg.send_text("🤖 Rozumiem na razie proste pytania: cena, ryzyko, plan, warunki, mój zakup / kiedy "
                              "sprzedać. Żeby rozmawiać o czymkolwiek, włącz czat AI: skrót na pulpicie "
                              "„ETH Bot - konfiguracja czatu AI”.")

    # -- zakup do pilnowania z Telegrama (działa też w chmurze, bez programu) ---
    def hold_command(self, cmd: str, text: str) -> None:
        s = self.last
        args = [a.lower() for a in text.split()[1:]]
        nums = [n for n in (_num(a) for a in args) if n is not None]
        hold = sp.load_hold()
        if cmd == "/sprzedalem":
            sp.clear_hold()
            self.tg.send_text("✅ Usunąłem zapisany zakup – już go nie pilnuję.")
            return
        if cmd == "/moj":
            self.handle_chat("mój zakup kiedy sprzedać")
            return
        if s is None or not s.ok:
            self.tg.send_text("⏳ Analiza jeszcze się liczy albo dane są niedostępne. Spróbuj za chwilę.")
            return
        rate = FX.rate if (FX is not None and FX.ok) else None
        if cmd == "/kupilem":
            if not nums:
                self.tg.send_text("Napisz cenę zakupu 1 ETH, np.:\n<b>/kupilem 7300</b> (zł)\n<b>/kupilem 1800 usd</b>\n"
                                  "<b>/kupilem 7300 zl 0.5</b> (0.5 = ile ETH kupiłeś, nieobowiązkowe)")
                return
            ccy = "USD" if any(a in ("usd", "$", "dolar", "dolarow") for a in args) else "PLN"
            ref = s.price if ccy == "USD" else (s.price * rate if rate else None)
            if ref is None:
                self.tg.send_text("Brak kursu złotówki – podaj cenę w dolarach, np. /kupilem 1800 usd")
                return
            buy, amt = nums[0], (nums[1] if len(nums) > 1 else 0.0)
            if not 0.2 * ref <= buy <= 5 * ref:
                self.tg.send_text(f"Ta cena wygląda podejrzanie (teraz 1 ETH ≈ {sp.money(ref, ccy)}). "
                                  "Podaj cenę za 1 ETH, np. /kupilem 7300")
                return
            hold = sp.make_hold(buy, ccy, amt, s.asst["atr_d_pct"], load_settings()["fee_pct"])
            sp.save_hold(hold)
            self.tg.send_text("Zapisane. Jeśli trzymasz długo i chcesz własne ceny sprzedaży, napisz np.:\n"
                              "<b>/cele 10000 15000 18000</b>\n(opcjonalnie stop loss: <b>/cele 10000 15000 sl20</b> = −20%)")
            return
        if cmd == "/cele":
            if hold is None:
                self.tg.send_text("Najpierw zapisz zakup, np. <b>/kupilem 7300</b>")
                return
            sl = next((_num(a[2:]) for a in args if a.startswith("sl")), None)
            targets = [n for a, n in zip(args, (_num(a) for a in args)) if n is not None and not a.startswith("sl")]
            try:
                new = sp.make_hold(hold["buy"], hold["ccy"], hold.get("amount_eth", 0), s.asst["atr_d_pct"],
                                   hold.get("fee_pct", 0.4), hold["bought_at"], mode="long", targets=targets,
                                   fracs=[0.3, 0.3][:max(0, len(targets) - 1)], sl_pct=sl or 20, trail_pct=15)
            except ValueError as exc:
                self.tg.send_text(esc(exc))
                return
            sp.save_hold(new)  # nowy id -> bot wyśle pełny plan przy najbliższym sprawdzeniu
            self.tg.send_text("✅ Zapisałem Twoje cele. Za chwilę przyślę cały plan.")

    def handle_command(self, cmd: str, text: str = "") -> None:
        settings = load_settings()
        s = self.last
        if cmd in ("/cel", "/kupiłem", "/sprzedałem", "/mój"):  # literówki i polskie znaki
            alias = {"/cel": "/cele", "/kupiłem": "/kupilem", "/sprzedałem": "/sprzedalem", "/mój": "/moj"}[cmd]
            text = alias + (text or cmd)[len(cmd):]
            cmd = alias
        if cmd in ("/start", "/pomoc", "/help"):
            self.tg.send_text(HELP)
            return
        if cmd in ("/kupilem", "/cele", "/sprzedalem", "/moj"):
            self.hold_command(cmd, text or cmd)
            return
        if cmd in ("/dolki", "/dołki"):
            arg = (text.split()[1].lower() if len(text.split()) > 1 else "")
            if arg in ("wl", "wł", "on", "tak", "wlacz", "włącz"):
                self.state["dip_on"] = True
                self.tg.send_text("🎣 Łowca dołków <b>włączony</b>. Napiszę, gdy ETH mocno spadnie i pojawią się oznaki "
                                  "odbicia. To tryb ryzykowny – na historii często się mylił. Wyłączysz: /dolki wyl")
            elif arg in ("wyl", "wył", "off", "nie", "wylacz", "wyłącz"):
                self.state["dip_on"] = False
                self.tg.send_text("🎣 Łowca dołków <b>wyłączony</b>.")
            else:
                on = self.state.get("dip_on", False)
                self.tg.send_text(f"🎣 Łowca dołków jest teraz <b>{'włączony' if on else 'wyłączony'}</b>.\n"
                                  "/dolki wl – włącz · /dolki wyl – wyłącz\nWyniki na historii: /wstecz")
            _write_json(STATE_PATH, self.state)
            return
        if cmd in ("/wstecz", "/piesek"):
            self._typing()
            try:
                from eth import replay as rp
                cap = settings.get("capital_usd", settings["capital"])
                if settings.get("capital_ccy") == "PLN" and FX is not None and FX.ok:
                    cap = settings["capital"] / FX.rate
                self.tg.send_text(rp.summary_text(rp.replay({**settings, "capital_usd": cap}, 10)))
            except Exception as exc:  # noqa: BLE001
                log.exception("analiza wsteczna")
                self.tg.send_text(f"⚠ Nie udało się policzyć analizy wstecznej: {exc}")
            return
        if cmd == "/nowy":
            if getattr(self, "ai", None) is not None:
                self.ai.reset()
            self.tg.send_text("🧹 Zaczynam rozmowę od nowa (zapomniałem poprzednie pytania).")
            return
        if s is None or not s.ok:
            self.tg.send_text("⏳ Analiza jeszcze się liczy albo dane są niedostępne. Spróbuj za chwilę.")
            return
        if cmd == "/status":
            self.tg.send_text(fmt_status(s, settings))
        elif cmd == "/plan":
            self.tg.send_text(f"{fmt_plan(s, settings)}\n\n{DISCLAIMER}")
        elif cmd == "/ryzyko":
            self.tg.send_text(f"{fmt_risk(s)}\n\n{DISCLAIMER}")
        elif cmd == "/warunki":
            self.tg.send_text(f"<b>{esc(s.asst['verdict'])}</b>\n{fmt_conditions(s)}")
        else:
            self.tg.send_text("Nie znam tej komendy. Wpisz /pomoc.")

    # -- jeden cykl analizy -------------------------------------------------
    def cycle(self) -> None:
        global FX
        try:
            FX = fxm.get_usd_pln()
        except Exception as exc:  # noqa: BLE001 – brak kursu nie może zatrzymać bota
            log.warning("kurs USD/PLN: %s", exc)
        settings = load_settings()
        s = self.analyzer.run(settings)
        self.last = s
        status = {"last_run": time.time(), "ok": s.ok, "telegram": self.tg.enabled, "error": s.error}
        if not s.ok:
            log.warning("analiza nieudana: %s", s.error)
            if self.state.get("data_ok", True):
                self.notify(f"⚠️ <b>Brak danych z giełdy</b> – bot nie ocenia rynku do czasu powrotu danych.\n{esc(s.error)[:300]}")
            self.state["data_ok"] = False
            _write_json(STATE_PATH, self.state)
            _write_json(STATUS_PATH, status)
            return

        events = self.detect_events(s, settings)
        if getattr(self, "_first_status", False):
            self._first_status = False
            nxt = {"NO": "Dam znać, gdy warunki zaczną się poprawiać.",
                   "WATCH": "Dam znać, gdy pojawi się sygnał wejścia albo sytuacja się pogorszy.",
                   "BUY": "Warunki są teraz sprzyjające – plan poniżej.",
                   "NODATA": "Dam znać, gdy dane wrócą."}[s.asst["code"]]
            body = fmt_status(s, settings).replace(f"\n\n{DISCLAIMER}", "")
            extra = f"\n\n{fmt_plan(s, settings)}" if s.asst["code"] == "BUY" else ""
            self.notify(f"📍 <b>Stan rynku teraz</b>\n{body}\n\n➜ {nxt}{extra}\n\n{DISCLAIMER}")
        for text, important in events:
            self.notify(text, important=important)
        self.check_hold(s)
        try:
            self.dip_check(s)
        except Exception:  # noqa: BLE001 – dodatkowy tryb nie może zatrzymać bota
            log.exception("łowca dołków")
        try:
            self.paper_step(s, settings)
        except Exception:  # noqa: BLE001 – symulacja nie może zatrzymać bota
            log.exception("ćwiczenia na niby")

        # SL/TP pozycji, gwałtowne ruchy, przebicia poziomów, zmiana trendu, skok zmienności
        user_levels = []
        for x in str(settings.get("user_levels", "")).split(","):
            try:
                user_levels.append(float(x.strip().replace(" ", "")))
            except ValueError:
                pass
        self.alert_engine.evaluate({
            "price": s.price, "ret_15m_pct": s.ret_15m_pct, "levels": s.levels,
            "trend_labels": {k: v for k, v in s.trend_labels.items() if k in ("4h", "1D")},
            "atr_pct": s.atr_pct, "atr_pct_median": s.atr_pct_median, "risk_decision": None,
            "positions": _read_json(POS_PATH, []), "data_ok": s.data_ok,
        }, {"move_pct": settings["move_pct"], "vol_mult": settings["vol_mult"], "user_levels": user_levels})

        status.update({"verdict": s.asst["verdict"], "overall": s.asst["overall"], "price": s.price,
                       "risk_word": s.asst["risk_word"]})
        _write_json(STATE_PATH, self.state)
        _write_json(STATUS_PATH, status)
        log.info("cykl OK: ETH %.2f, %s (%.0f%%), ryzyko %s", s.price, s.asst["code"], s.asst["overall"],
                 s.asst["risk_word"])

    def dip_check(self, s: eng.Snapshot) -> None:
        """🎣 Łowca dołków – tylko gdy włączony komendą /dolki wl."""
        if not self.state.get("dip_on") or s.h1 is None or not s.data_ok:
            return
        h1 = s.h1[s.h1["closed"]].drop(columns="closed")
        sig = dipm.live_signal(ind.add_all(h1))
        if sig is None or self.state.get("dip_last") == str(sig["t"]):
            return
        self.state["dip_last"] = str(sig["t"])
        rate = FX.rate if (FX is not None and FX.ok) else None
        self.notify(dipm.message(sig, rate), important=True)

    def paper_step(self, s: eng.Snapshot, settings: dict) -> None:
        """Ćwiczenia na niby: wirtualne kupno przy sygnale wejścia, sprzedaż wg planu. Bez prawdziwych pieniędzy."""
        entry_now, self._entry_now = getattr(self, "_entry_now", False), False
        acc = pp.load()
        cmd = pp.pop_command()
        if acc is None or (cmd and cmd.get("cmd") == "reset"):
            start = float(cmd.get("start_usd")) if cmd and cmd.get("start_usd") else settings["capital_usd"]
            acc = pp.new_account(start, s.price)
            if cmd:
                self.notify(f"🧪 <b>[NA NIBY] Nowe konto ćwiczeniowe</b>: {u(start)} wirtualnych pieniędzy.")
        if cmd and "enabled" in cmd:
            acc["enabled"] = bool(cmd["enabled"])
        if not s.data_ok:
            pp.save(acc)
            return
        fee, slip = settings["fee_pct"], settings["slip_bp"]
        o = acc.get("open")
        if o:
            peak = sp.peak_since(s.h1, o["opened"], s.price)
            for e in pp.step(acc, s.price, peak, s.trend_scores, fee, slip):
                if e["closed"]:
                    r = e["record"]
                    self.notify(f"🧪 <b>[NA NIBY] Sprzedałem resztę – {r['reason']}</b> po {u(e['price'], 2)}\n"
                                f"Wynik tej transakcji: <b>{r['pnl_pct']:+.2f}% ({'+' if r['pnl_usd'] >= 0 else '−'}"
                                f"{u(abs(r['pnl_usd']), 2)})</b>\nKonto ćwiczeniowe: {u(acc['cash'])}\n"
                                f"<i>To symulacja – żadne pieniądze nie zostały użyte.</i>")
                else:
                    self.notify(f"🧪 <b>[NA NIBY] Sprzedałem {e['qty']:.4f} ETH – {pp.REASON[e['stage']]}</b> "
                                f"po {u(e['price'], 2)}\n<i>To symulacja.</i>")
        elif entry_now and acc.get("enabled", True):
            t = pp.open_trade(acc, s.price, s.asst["atr_d_pct"], settings["risk_pct"], fee, slip)
            if t:
                pl = t["plan"]
                self.notify(f"🧪 <b>[NA NIBY] Kupiłem {t['qty']:.4f} ETH</b> po {u(t['entry'], 2)} "
                            f"(za {u(t['cost'])})\nStop loss {u(pl['sl'], 2)} · cele {u(pl['tp'][0], 2)} / "
                            f"{u(pl['tp'][1], 2)} / {u(pl['tp'][2], 2)}\n"
                            f"<i>Ćwiczenie – sprawdzamy, czy sygnały bota zarabiają. Żadne pieniądze nie zostały użyte.</i>")
        pp.save(acc)

    def check_hold(self, s: eng.Snapshot) -> None:
        """Zakładka „Prosta”: kiedy sprzedać to, co kupiłeś(-aś)."""
        hold = sp.load_hold()
        if hold is None:
            self.state.pop("simple", None)
            return
        if not s.data_ok:
            return  # przy nieaktualnych danych nie wysyłamy sygnałów sprzedaży
        rate = FX.rate if (FX is not None and FX.ok) else None
        ev = sp.evaluate(hold, s.price, sp.peak_since(s.h1, hold["bought_at"], s.price), rate, s.trend_scores)
        if ev["stage"] == "NOFX":
            return
        for code in sp.bot_events(hold, ev, self.state):
            if code == "NEW":
                self.notify(fmt_hold_new(hold))
            else:
                self.notify(fmt_hold_stage(hold, ev, code), important=code not in ("WEAK",),
                            toast_title="ETH – czas sprzedać?")

    def detect_events(self, s: eng.Snapshot, settings: dict) -> list[tuple[str, bool]]:
        """Porównuje z poprzednim stanem i zwraca listę (wiadomość, ważna?)."""
        ev: list[tuple[str, bool]] = []
        st = self.state
        code, risk_word = s.asst["code"], s.asst["risk_word"]

        if not s.data_ok and st.get("data_ok", True):
            ev.append(("⚠️ <b>Dane rynkowe mogą być nieaktualne</b> – bot wstrzymuje oceny do czasu odświeżenia.", False))
        if s.data_ok and st.get("data_ok") is False:
            ev.append(("✅ Dane rynkowe znów aktualne – bot wznawia oceny.", False))
        st["data_ok"] = s.data_ok

        # Ochrona przed spamem: nowa ocena musi utrzymać się przez N kolejnych cykli
        confirm = max(1, int(load_bot_cfg().get("confirm_cycles", 2)))
        prev = st.get("verdict_code")
        if prev is not None and code != prev and code != "NODATA":
            if st.get("pending_code") == code:
                st["pending_n"] = st.get("pending_n", 0) + 1
            else:
                st["pending_code"], st["pending_n"] = code, 1
            if st["pending_n"] < confirm:
                code_confirmed = False
            else:
                code_confirmed = True
        else:
            st.pop("pending_code", None)
            st.pop("pending_n", None)
            code_confirmed = prev is None
        if code_confirmed and prev is not None and code != prev and code != "NODATA" and prev != "NODATA":
            if code == "BUY":
                ev.append((fmt_entry_signal(s, settings), True))
                self._entry_now = True  # dla ćwiczeń na niby
            elif prev == "BUY":
                ev.append((fmt_exit_signal(s, code), True))
            else:
                ev.append((f"ℹ️ Zmiana oceny asystenta: <b>{esc(eng.VERDICTS[prev][0])}</b> → "
                           f"<b>{esc(s.asst['verdict'])}</b> · ETH {u(s.price, 2)} · ocena okazji "
                           f"{s.asst['overall']:.0f}%\n\n{DISCLAIMER}", False))
        if code != "NODATA" and code_confirmed:
            st["verdict_code"] = code
            st.pop("pending_code", None)
            st.pop("pending_n", None)

        # Wczesne ostrzeżenie: warunki się poprawiają (jeszcze bez sygnału wejścia). Raz, do czasu spadku < 50%.
        ov = float(s.asst["overall"])
        if s.data_ok and code != "BUY" and ov >= 60 and not st.get("near_sent"):
            missing = [n for ok, _, n in s.asst["conds"] if not ok]
            ev.append((f"🟡 <b>ZBLIŻA SIĘ OKAZJA</b> – warunki się poprawiają (ocena okazji {ov:.0f}%, "
                       f"{s.asst['n_ok']} z {len(s.asst['conds'])} warunków).\nETH {u(s.price, 2)} · "
                       f"to jeszcze NIE jest sygnał wejścia.\n\n<b>Brakuje:</b>\n"
                       + "\n".join(f"➜ {esc(m)}" for m in missing[:3])
                       + f"\n\nGdy warunki się spełnią, dostaniesz sygnał z gotowym planem.\n\n{DISCLAIMER}", False))
            st["near_sent"] = True
        elif ov < 50 or code == "BUY":
            st["near_sent"] = False

        prev_r = st.get("risk_word")
        if prev_r is not None and risk_word != prev_r and s.data_ok:
            up = ["UMIARKOWANE", "ŚREDNIE", "WYSOKIE"]
            arrow = "⬆️ wzrosło" if up.index(risk_word) > up.index(prev_r) else "⬇️ spadło"
            ev.append((f"{arrow} <b>ryzyko: {prev_r} → {risk_word}</b>\n{fmt_risk(s)}", risk_word == "WYSOKIE"))
        if s.data_ok:
            st["risk_word"] = risk_word

        cfg = load_bot_cfg()
        today = datetime.now().strftime("%Y-%m-%d")
        if datetime.now().hour >= int(cfg.get("daily_hour", 9)) and st.get("daily_sent") != today and s.data_ok:
            ev.append((fmt_daily(s, settings), False))
            st["daily_sent"] = today
        return ev

    # -- pętla główna -------------------------------------------------------
    def run_forever(self) -> None:
        # interval_s (sekundy) ma pierwszeństwo; minimum 30 s ze względu na limity API Kraken
        if "interval_s" in self.cfg:
            interval = max(30, int(self.cfg["interval_s"]))
        else:
            interval = max(1, int(self.cfg.get("interval_min", 1))) * 60
        down_since = self.state.get("last_seen")
        gap = ""
        if down_since and time.time() - down_since > max(interval * 3, 600):
            gap = (f"\nUwaga: bot nie działał od {datetime.fromtimestamp(down_since):%d.%m %H:%M} "
                   f"(np. komputer był wyłączony) – w tym czasie nie było powiadomień.")
        every = f"{interval} s" if interval < 120 else f"{interval // 60} min"
        self.notify(f"🤖 <b>ETH Bot działa</b> – sam sprawdzam rynek co {every}.{gap}\n\n"
                    f"<b>Nie musisz nic pisać.</b> Sam wyślę Ci wiadomość, gdy:\n"
                    f"🟡 zbliża się okazja (warunki się poprawiają),\n"
                    f"🟢 warto wejść – z gotowym planem: ile kupić, stop loss, cele zysku,\n"
                    f"🟠 trzeba wyjść / warunki przestały być spełnione,\n"
                    f"💰 czas sprzedać ETH, które kupiłeś(-aś) – wpisz cenę zakupu w programie, zakładka „Prosta”,\n"
                    f"🔴 Twoja pozycja dojdzie do stop lossa lub celu zysku,\n"
                    f"⚡ rynek gwałtownie się ruszy albo wzrośnie ryzyko,\n"
                    f"☀️ codziennie rano – krótkie podsumowanie.\n\n"
                    f"💬 Możesz też w każdej chwili <b>napisać do mnie pytanie</b> zwykłym językiem.\n\n"
                    f"Za chwilę wyślę aktualny stan rynku.", important=False)
        self._first_status = True
        next_cycle = 0.0
        while True:
            now = time.time()
            if now >= next_cycle:
                try:
                    self.cycle()
                except Exception:  # noqa: BLE001
                    log.exception("błąd cyklu")
                next_cycle = now + interval
                self.state["last_seen"] = time.time()
                _write_json(STATE_PATH, self.state)
            # czekamy na wiadomości do następnego cyklu analizy (odpowiedź na pytanie przychodzi od razu)
            self.poll_commands(wait_s=max(1, min(25, int(next_cycle - time.time()))))


class _Fanout(al.Notifier):
    """Przekazuje alerty silnika AlertEngine do bota (Telegram + toast dla ważnych)."""

    def __init__(self, bot: Bot):
        self.bot = bot

    def send(self, alert: al.Alert) -> None:
        icon = {"KRYTYCZNE": "🔴", "UWAGA": "🟡", "INFO": "🔵"}.get(alert.severity, "🔔")
        self.bot.notify(f"{icon} <b>{esc(alert.message)}</b>\n<i>{alert.kind}</i>",
                        important=alert.severity == "KRYTYCZNE" or alert.kind == "SL/TP")


def run_cloud_once() -> None:
    """Chmura (GitHub Actions): odpowiedz na wiadomości, przelicz rynek, wyślij zdarzenia, zapisz stan i zakończ.
    Stan (data/) przenoszony między uruchomieniami przez pamięć podręczną GitHub Actions."""
    bot = Bot()
    if not bot.tg.enabled:
        log.error("Brak TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID – ustaw sekrety repozytorium.")
        print("Brak sekretów Telegrama.")
        sys.exit(1)
    last = bot.state.get("last_seen")
    if not bot.state.get("cloud_hello"):
        bot.notify("☁️ <b>ETH Bot działa teraz w chmurze GitHuba</b> – także gdy komputer jest wyłączony.\n"
                   "Sprawdzam rynek mniej więcej co 5–15 minut i sam wyślę powiadomienia jak dotąd.\n\n"
                   "Twój zakup do pilnowania zapisujesz tutaj:\n<b>/kupilem 7300</b> – cena 1 ETH w zł "
                   "(albo <b>/kupilem 1800 usd</b>)\n<b>/cele 10000 15000 18000</b> – Twoje ceny sprzedaży\n"
                   "<b>/moj</b> – jak stoi Twój zakup · <b>/sprzedalem</b> – usuń\n\n"
                   "Na pytania i komendy odpowiadam przy najbliższym sprawdzeniu (do kilkunastu minut).")
        bot.state["cloud_hello"] = True
    elif last and time.time() - last > 3 * 3600:
        bot.notify(f"ℹ️ Przerwa w działaniu chmury od {datetime.fromtimestamp(last):%d.%m %H:%M} – "
                   "w tym czasie nie było powiadomień.")
    try:
        bot.cycle()
    except Exception:  # noqa: BLE001
        log.exception("błąd cyklu")
    if os.environ.get("ETH_TEST") == "true" and bot.last is not None:  # przycisk „test” w zakładce Actions
        bot.notify("🧪 <b>Wiadomość testowa z chmury GitHuba</b> – bot działa, komputer nie jest potrzebny.\n\n"
                   + fmt_status(bot.last, load_settings()))
    bot.poll_commands(wait_s=0)  # komendy po analizie – odpowiedzi na świeżych danych
    bot.state["last_seen"] = time.time()
    _write_json(STATE_PATH, bot.state)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CLOUD or "--chmura" in sys.argv:  # log tylko na ekran (widoczny w zakładce Actions na GitHubie)
        logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        run_cloud_once()
        return
    logging.basicConfig(filename=DATA_DIR / "bot.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = sys.stderr = open(DATA_DIR / "bot.log", "a", encoding="utf-8")
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))  # tylko jedna kopia bota naraz
    except OSError:
        log.info("bot już działa – kończę tę kopię")
        return
    log.info("start bota")
    bot = Bot()
    if "--raz" in sys.argv:  # pojedynczy cykl (test)
        bot.cycle()
        return
    bot.run_forever()


if __name__ == "__main__":
    main()
