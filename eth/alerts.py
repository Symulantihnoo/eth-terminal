"""Alerty w aplikacji. Architektura z wymiennymi kanałami (Notifier) – później można dodać Telegram.

Kanał Telegram jest przygotowany (TelegramNotifier), ale WYŁĄCZONY domyślnie: wymaga zmiennych
środowiskowych TELEGRAM_BOT_TOKEN i TELEGRAM_CHAT_ID oraz jawnego włączenia w kodzie/konfiguracji.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .data import DATA_DIR

STATE_PATH = DATA_DIR / "alerts_state.json"
HISTORY_PATH = DATA_DIR / "alerts_history.jsonl"


@dataclass
class Alert:
    ts: float
    kind: str        # ruch | poziom | trend | zmienność | SL/TP | ryzyko
    severity: str    # INFO | UWAGA | KRYTYCZNE
    message: str
    key: str         # klucz deduplikacji


class Notifier:
    def send(self, alert: Alert) -> None:  # pragma: no cover – interfejs
        raise NotImplementedError


class InAppNotifier(Notifier):
    """Zapisuje alerty do pliku historii; dashboard je wyświetla."""

    def __init__(self, path: Path = HISTORY_PATH):
        self.path = path

    def send(self, alert: Alert) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(alert), ensure_ascii=False) + "\n")


BOT_CONFIG_PATH = DATA_DIR / "bot_config.json"


def load_bot_config() -> dict:
    """Konfiguracja Telegrama: data/bot_config.json (tworzy kreator bot_setup.py) lub zmienne środowiskowe."""
    cfg = {}
    try:
        cfg = json.loads(BOT_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    cfg.setdefault("telegram_token", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    cfg.setdefault("telegram_chat_id", os.environ.get("TELEGRAM_CHAT_ID", ""))
    return cfg


class TelegramNotifier(Notifier):
    """Wysyła wiadomości przez Twojego prywatnego bota Telegram. Nieaktywny bez tokenu i chat_id."""

    def __init__(self, enabled: bool = False, token: str | None = None, chat_id: str | None = None):
        cfg = load_bot_config()
        self.token = token or cfg.get("telegram_token") or ""
        self.chat_id = str(chat_id or cfg.get("telegram_chat_id") or "")
        self.enabled = enabled and bool(self.token and self.chat_id)

    def send_text(self, text: str) -> bool:
        if not self.enabled:
            return False
        import requests
        r = requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                          json={"chat_id": self.chat_id, "text": text[:4000], "parse_mode": "HTML",
                                "disable_web_page_preview": True}, timeout=15)
        return r.ok

    def send(self, alert: Alert) -> None:
        icon = {"KRYTYCZNE": "🔴", "UWAGA": "🟡", "INFO": "🔵"}.get(alert.severity, "🔔")
        self.send_text(f"{icon} <b>{alert.severity}</b>: {alert.message}")


class WindowsToastNotifier(Notifier):
    """Wyskakujące powiadomienie Windows (bez dodatkowych bibliotek, przez wbudowany PowerShell)."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled and os.name == "nt"

    def send_text(self, title: str, body: str) -> bool:
        if not self.enabled:
            return False
        import subprocess
        from xml.sax.saxutils import escape
        xml = (f"<toast><visual><binding template='ToastGeneric'><text>{escape(title[:120])}</text>"
               f"<text>{escape(body[:400])}</text></binding></visual></toast>")
        ps = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
            "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml($env:ETH_TOAST_XML);"
            "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
            "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show($t)"
        )
        env = {**os.environ, "ETH_TOAST_XML": xml}
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env,
                           capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0

    def send(self, alert: Alert) -> None:
        self.send_text(f"ETH Terminal – {alert.severity}", alert.message)


def load_history(limit: int = 200, path: Path = HISTORY_PATH) -> list[dict]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    return [json.loads(l) for l in reversed(lines) if l.strip()]


class AlertEngine:
    def __init__(self, notifiers: list[Notifier] | None = None, state_path: Path = STATE_PATH,
                 cooldown_s: int = 1800):
        self.notifiers = notifiers or [InAppNotifier()]
        self.state_path = state_path
        self.cooldown_s = cooldown_s
        self.state = self._load()

    def _load(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {"last_sent": {}, "prev": {}}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")

    def _emit(self, out: list, kind, severity, msg, key, now):
        last = self.state["last_sent"].get(key)
        if last is not None and now - last < self.cooldown_s:
            return
        a = Alert(now, kind, severity, msg, key)
        for n in self.notifiers:
            try:
                n.send(a)
            except Exception:  # noqa: BLE001 – kanał zewnętrzny nie może zatrzymać aplikacji
                pass
        self.state["last_sent"][key] = now
        out.append(a)

    def evaluate(self, snap: dict, cfg: dict) -> list[Alert]:
        """snap: price, ret_15m_pct, levels{supports,resistances}, trend_labels{tf: label}, atr_pct, atr_pct_median,
        risk_decision, positions[{id, kierunek, SL, TP1..}], data_ok."""
        now = snap.get("now", time.time())
        out: list[Alert] = []
        prev = self.state.setdefault("prev", {})
        if not snap.get("data_ok", True):
            self._save()
            return out
        price = snap["price"]

        r = snap.get("ret_15m_pct")
        if r is not None and abs(r) >= cfg.get("move_pct", 1.5):
            self._emit(out, "ruch", "UWAGA", f"Gwałtowny ruch ETH: {r:+.2f}% w 15 min (cena {price:,.2f})",
                       f"ruch_{'up' if r > 0 else 'dn'}", now)

        prev_price = prev.get("price")
        if prev_price:
            for lvl, _ in snap.get("levels", {}).get("resistances", []):
                if prev_price < lvl <= price:
                    self._emit(out, "poziom", "UWAGA", f"Przebicie oporu {lvl:,.2f} w górę", f"lvl_up_{lvl:.0f}", now)
            for lvl, _ in snap.get("levels", {}).get("supports", []):
                if prev_price > lvl >= price:
                    self._emit(out, "poziom", "UWAGA", f"Przebicie wsparcia {lvl:,.2f} w dół", f"lvl_dn_{lvl:.0f}", now)
            for lvl in cfg.get("user_levels", []):
                if (prev_price - lvl) * (price - lvl) <= 0 and prev_price != price:
                    self._emit(out, "poziom", "UWAGA", f"Cena przecięła Twój poziom {lvl:,.2f}", f"user_{lvl}", now)

        prev_tr = prev.get("trend", {})
        for tf, lab in snap.get("trend_labels", {}).items():
            if tf in prev_tr and prev_tr[tf] != lab:
                self._emit(out, "trend", "INFO", f"Zmiana trendu {tf}: {prev_tr[tf]} → {lab}", f"trend_{tf}_{lab}", now)

        ap, med = snap.get("atr_pct"), snap.get("atr_pct_median")
        if ap and med and ap >= cfg.get("vol_mult", 1.8) * med:
            self._emit(out, "zmienność", "UWAGA", f"Skok zmienności: ATR {ap:.2f}% vs mediana {med:.2f}%", "vol_spike", now)

        for p in snap.get("positions", []):
            sgn = 1 if p.get("kierunek", "LONG") == "LONG" else -1
            try:
                sl = float(p["SL"])
            except (KeyError, TypeError, ValueError):
                continue
            if sgn * (price - sl) <= 0:
                self._emit(out, "SL/TP", "KRYTYCZNE", f"Pozycja {p.get('id')}: osiągnięto Stop Loss {sl:,.2f}",
                           f"sl_{p.get('id')}", now)
            for tpk in ("TP1", "TP2", "TP3"):
                try:
                    tp = float(p.get(tpk) or "nan")
                except ValueError:
                    continue
                if tp == tp and sgn * (price - tp) >= 0:
                    self._emit(out, "SL/TP", "INFO", f"Pozycja {p.get('id')}: osiągnięto {tpk} {tp:,.2f}",
                               f"{tpk}_{p.get('id')}", now)

        dec = snap.get("risk_decision")
        if prev.get("risk_decision") and dec and dec != prev["risk_decision"]:
            self._emit(out, "ryzyko", "INFO", f"Zmiana oceny ryzyka: {prev['risk_decision']} → {dec}", f"risk_{dec}", now)

        prev.update({"price": price, "trend": snap.get("trend_labels", {}), "risk_decision": dec})
        self._save()
        return out
