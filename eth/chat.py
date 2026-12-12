"""Czat w bocie Telegram: odpowiada na pytania zwykłym językiem, na podstawie AKTUALNYCH danych programu.

* Z kluczem API Claude (data/ai_config.json albo zmienna ANTHROPIC_API_KEY) – model Claude dostaje bieżący stan
  rynku z programu (cena, ocena asystenta, warunki, ryzyko, Twój zakup z zakładki „Prosta”, ćwiczenia na niby)
  i odpowiada na dowolne pytanie.
* Bez klucza – proste odpowiedzi na typowe pytania (cena, ryzyko, plan, mój zakup).
Klucz zapisywany tylko lokalnie. Model nie ma dostępu do giełdy ani pieniędzy. To nie jest porada inwestycyjna.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
from datetime import datetime
from typing import Optional

from .data import DATA_DIR

AI_CONFIG_PATH = DATA_DIR / "ai_config.json"
DEFAULT_AI = {"model": "claude-opus-5-5", "effort": "low", "max_per_day": 60, "history_turns": 6}

SYSTEM_PROMPT = """Jesteś asystentem w bocie Telegram programu „ETH Intelligence Terminal”. Rozmawiasz po polsku z jedną \
osobą – początkującym inwestorem, który nie zna się na giełdzie. Pisz prosto, krótko (zwykle 3–8 zdań), bez żargonu; \
jeśli musisz użyć trudnego słowa, wyjaśnij je w nawiasie. To czat na telefonie: bez tabel i nagłówków, najwyżej krótka lista.

Na początku każdej wiadomości użytkownika dostajesz blok <dane_programu> z AKTUALNYMI danymi z programu (cena ETH, ocena \
asystenta, warunki kupna, ryzyko, poziomy, prognozy, zakup użytkownika i jego plan sprzedaży, konto ćwiczeniowe). \
Liczby, ceny i oceny bierz WYŁĄCZNIE z tego bloku. Nie wymyślaj cen, dat ani wiadomości z rynku. Jeśli czegoś nie ma \
w danych (np. pytanie o newsy, inne kryptowaluty, przyszłe ceny), powiedz wprost, że program tego nie wie.

Zasady:
- Nie jesteś doradcą inwestycyjnym. Nie mów „kup” ani „sprzedaj” jako polecenia. Możesz wyjaśnić, co pokazuje program \
i co mówi plan użytkownika (np. „Twój plan mówi: przy 10 000 zł sprzedaj 30%”), a decyzję zostaw użytkownikowi.
- Bądź uczciwy co do jakości modelu: jeśli dane mówią, że prognozy nie są lepsze od statystyki albo backtest jest \
na minusie – powiedz to. Nikt nie zna przyszłej ceny; nie obiecuj zysków.
- Zawsze promuj bezpieczeństwo: stop loss, małe kwoty, brak dźwigni i pożyczek, nie więcej niż można stracić.
- Nigdy nie proś o hasła, kody 2FA, klucze API ani dane karty; jeśli użytkownik je poda – ostrzeż i każ je zmienić.
- Program i bot niczego nie kupują ani nie sprzedają – robi to użytkownik na giełdzie.
- Gdy pytanie dotyczy obsługi programu: zakładka „Prosta” (wpisanie zakupu i celów sprzedaży, zlecenia na giełdzie), \
„Ćwiczenia na niby” (wirtualne konto), „Asystent” (czy kupić), „Podsumowanie”; skróty na pulpicie „ETH Bot - start/stop”.
- Odpowiadaj zwykłym tekstem. Pogrubienie: **tak**. Bez innych znaczników."""


# ---------------------------------------------------------------------------
def load_ai_config(path=AI_CONFIG_PATH) -> dict:
    cfg = dict(DEFAULT_AI)
    try:
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        pass
    if not cfg.get("api_key") and os.environ.get("ANTHROPIC_API_KEY"):
        cfg["api_key"] = os.environ["ANTHROPIC_API_KEY"]
    return cfg


def ai_enabled(cfg: dict) -> bool:
    return bool(cfg.get("api_key")) and cfg.get("enabled", True)


def _f(x, dec=2) -> str:
    try:
        return f"{float(x):,.{dec}f}".replace(",", " ")
    except (TypeError, ValueError):
        return "?"


def build_context(s, settings: dict, fx=None, hold: Optional[dict] = None, hold_ev: Optional[dict] = None,
                  paper: Optional[dict] = None, paper_stats: Optional[dict] = None) -> str:
    """Zwięzły opis bieżącego stanu programu (tekst) dla modelu."""
    rate = fx.rate if (fx is not None and getattr(fx, "ok", False)) else None
    zl = (lambda usd: f" (≈ {_f(usd * rate, 0)} zł)") if rate else (lambda usd: "")
    L = [f"Czas analizy: {datetime.fromtimestamp(s.time):%d.%m.%Y %H:%M} (czas lokalny). "
         f"Dane aktualne: {'tak' if s.data_ok else 'NIE – mogą być nieaktualne'}."]
    L.append(f"Cena ETH: {_f(s.price)} USD{zl(s.price)}; zmiana 24h: {s.chg24:+.2f}%. "
             + (f"Kurs USD/PLN: {rate:.4f}." if rate else "Kurs USD/PLN niedostępny."))
    a = s.asst or {}
    if a:
        L.append(f"Ocena asystenta: {a.get('verdict')} – ocena okazji {a.get('overall', 0):.0f}% "
                 f"({a.get('n_ok')} z {len(a.get('conds', []))} warunków kupna spełnionych). "
                 f"Sygnał „warto kupić” pojawia się dopiero przy ocenie ≥ 70%.")
        for ok, txt, need in a.get("conds", []):
            L.append(f"  [{'TAK' if ok else 'NIE'}] {txt}" + ("" if ok else f" → potrzeba: {need}"))
        L.append(f"Ryzyko teraz: {a.get('risk_word')}. Typowy dzienny ruch ±{a.get('atr_d_pct', 0):.1f}%, "
                 f"najgorszy dzień w 90 dniach {a.get('worst_d', 0):+.1f}%, najgłębszy spadek od szczytu w 90 dniach "
                 f"{a.get('dd90', 0):.1f}%.")
        pr = a.get("probs_ref")
        if pr is not None:
            L.append(f"Historyczne częstości w podobnych sytuacjach (horyzont {a.get('src_h')}): wzrost {pr[2]:.0%}, "
                     f"w bok {pr[1]:.0%}, spadek {pr[0]:.0%}.")
    if s.risk is not None:
        L.append(f"Risk Score (ocena modelu 0–100, wyżej = gorsze warunki, to nie szansa straty): kupno "
                 f"{s.risk.score_long:.0f}, decyzja modelu {s.risk.decision}.")
    if s.trend_labels:
        L.append("Trendy: " + ", ".join(f"{k}: {v}" for k, v in s.trend_labels.items()))
    lv = s.levels or {}
    sup = [p for p, *_ in lv.get("supports", [])[:2]]
    res = [p for p, *_ in lv.get("resistances", [])[:2]]
    if sup or res:
        L.append("Poziomy (USD): wsparcia „podłogi” " + ", ".join(_f(p, 0) for p in sup)
                 + "; opory „sufity” " + ", ".join(_f(p, 0) for p in res))
    for hz, fr in (s.forecasts or {}).items():
        if fr is not None:
            skill = (fr.metrics or {}).get("skill_vs_bazowy")
            L.append(f"Prognoza {hz}: " + (f"niewiarygodna ({fr.reason})" if not fr.reliable else
                     f"wzrost {fr.probs[2]:.0%}/bok {fr.probs[1]:.0%}/spadek {fr.probs[0]:.0%}"
                     + (f"; jakość vs prosta statystyka: {skill:+.0%}" if skill is not None else "")))
    sc, sz = s.scenario_long or {}, s.sizing or {}
    if sc and "ilość_ETH" in sz:
        L.append(f"Plan, gdyby ktoś kupował teraz (kapitał {settings.get('capital_txt', '')}, ryzyko "
                 f"{settings.get('risk_pct')}%): kup maks. {sz['ilość_ETH']:.4f} ETH, stop loss {_f(sc['stop_loss'])} "
                 f"USD, cele {', '.join(_f(t) for t in sc['tp'])} USD, maks. strata ok. {_f(sz['maks_strata_USDT'], 0)} USD.")
    if hold:
        c = "zł" if hold.get("ccy") == "PLN" else "USD"
        goals = "; ".join(f"cel {i + 1}: {_f(t)} {c} (sprzedać {f * 100:.0f}% pozycji)"
                          for i, (t, f) in enumerate(zip(hold["tp"], hold.get("tp_frac") or [])))
        L.append(f"ZAKUP UŻYTKOWNIKA (zakładka Prosta, plan {'długoterminowy' if hold.get('mode') == 'long' else 'krótkoterminowy'}): "
                 f"kupił po {_f(hold['buy'])} {c}, ilość {hold.get('amount_eth') or 'nie podano'} ETH, "
                 f"{datetime.fromtimestamp(hold['bought_at']):%d.%m.%Y}. Stop loss {_f(hold['sl'])} {c} "
                 f"(−{hold['sl_pct']:.0f}%); {goals}; po 1. celu stop ochronny {hold.get('trail_pct', 0):.0f}% od szczytu.")
        if hold_ev and hold_ev.get("price") is not None:
            L.append(f"  Teraz: {_f(hold_ev['price'])} {c}, wynik {hold_ev['pnl_pct']:+.2f}% po opłatach, "
                     f"etap planu: {hold_ev['stage']}" + (f", {hold_ev['near']}" if hold_ev.get("near") else "")
                     + f", aktualny stop {_f(hold_ev['stop'])} {c}.")
    else:
        L.append("Użytkownik nie wpisał żadnego zakupu w zakładce Prosta.")
    if paper and paper_stats:
        L.append(f"Ćwiczenia na niby (wirtualne konto, nie prawdziwe pieniądze): {paper_stats['n']} zakończonych "
                 f"transakcji, wynik konta {paper_stats['ret_pct']:+.2f}% vs kup-i-trzymaj {paper_stats['bh_pct']:+.2f}%, "
                 f"otwarta transakcja: {'tak' if paper.get('open') else 'nie'}.")
    return "\n".join(L)


def tg_html(text: str) -> str:
    """Tekst modelu -> bezpieczny HTML Telegrama (tylko pogrubienia)."""
    t = html.escape(text.strip(), quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t, flags=re.S)
    return t[:3900]


class ChatAI:
    """Rozmowa z Claude z krótką pamięcią (ostatnie wymiany) i dziennym limitem pytań."""

    def __init__(self, cfg: dict | None = None, client=None):
        self.cfg = cfg or load_ai_config()
        self._client = client
        self.history: list[dict] = []
        self.day, self.count = "", 0

    @property
    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.cfg["api_key"], timeout=90.0, max_retries=2)
        return self._client

    def over_limit(self) -> bool:
        today = datetime.now().strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.count = today, 0
        return self.count >= int(self.cfg.get("max_per_day", 60))

    def ask(self, question: str, context: str) -> str:
        import anthropic
        if self.over_limit():
            return (f"Dzisiejszy limit pytań ({self.cfg.get('max_per_day')}) został wykorzystany – to ochrona przed "
                    "kosztami. Limit zmienisz w pliku data/ai_config.json (max_per_day).")
        self.count += 1
        user_turn = f"<dane_programu>\n{context}\n</dane_programu>\n\nPytanie: {question.strip()[:2000]}"
        msgs = self.history + [{"role": "user", "content": user_turn}]
        try:
            resp = self.client.beta.messages.create(
                model=self.cfg.get("model", DEFAULT_AI["model"]),
                max_tokens=4000,
                system=SYSTEM_PROMPT,
                output_config={"effort": self.cfg.get("effort", "low")},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                messages=msgs,
            )
        except anthropic.AuthenticationError:
            return "Klucz API jest nieprawidłowy albo wygasł. Uruchom skrót „ETH Bot - konfiguracja czatu AI”."
        except anthropic.PermissionDeniedError:
            return "Klucz API nie ma uprawnień (sprawdź konto i środki w console.anthropic.com)."
        except anthropic.RateLimitError:
            return "Za dużo pytań naraz – spróbuj za minutę."
        except anthropic.BadRequestError as e:
            msg = str(getattr(e, "message", e))
            if "credit" in msg.lower() or "billing" in msg.lower():
                return "Na koncie API skończyły się środki – doładuj je w console.anthropic.com (Billing)."
            return f"Błąd zapytania do AI: {msg[:200]}"
        except anthropic.APIStatusError as e:
            return f"Usługa AI chwilowo nie działa (błąd {e.status_code}). Spróbuj za chwilę."
        except anthropic.APIConnectionError:
            return "Brak połączenia z usługą AI. Sprawdź internet."
        if resp.stop_reason == "refusal":
            return "Na to pytanie nie mogę odpowiedzieć. Spróbuj zapytać inaczej."
        text = "\n".join(b.text for b in resp.content if b.type == "text").strip()
        if not text:
            return "Nie udało się przygotować odpowiedzi. Spróbuj zapytać inaczej."
        # pamięć rozmowy: same pytania i odpowiedzi (bez starych danych rynkowych – te są zawsze świeże)
        self.history += [{"role": "user", "content": f"Pytanie: {question.strip()[:2000]}"},
                         {"role": "assistant", "content": text}]
        self.history = self.history[-2 * int(self.cfg.get("history_turns", 6)):]
        return text

    def reset(self) -> None:
        self.history = []


# ---------------------------------------------------------------------------
# Bez klucza: proste rozpoznawanie typowych pytań -> istniejące odpowiedzi bota
# ---------------------------------------------------------------------------
_RULES = [
    ("hold", ("sprzeda", "mój zakup", "moj zakup", "kupiłem", "kupilem", "kupiłam", "zysk", "strat", "cel")),
    ("risk", ("ryzyk", "niebezpie", "bezpiecz")),
    ("plan", ("plan", "ile kupi", "stop loss", "stoploss", "sl ")),
    ("conds", ("warun", "czego brak", "na co czeka", "kiedy kupi", "kiedy wej")),
    ("status", ("cena", "kurs", "ile kosztuje", "status", "teraz", "rynek", "warto", "kupi")),
]


def simple_intent(text: str) -> Optional[str]:
    t = " " + text.lower() + " "
    for intent, keys in _RULES:
        if any(k in t for k in keys):
            return intent
    return None
