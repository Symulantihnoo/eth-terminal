"""Testy logiki bota (bez sieci – Telegram i powiadomienia Windows są podmienione)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot as botmod  # noqa: E402
from eth import engine as eng  # noqa: E402
from eth import risk as rk  # noqa: E402


def fake_snapshot(code="WATCH", risk_word="ŚREDNIE", data_ok=True, price=2000.0):
    verdict = eng.VERDICTS[code]
    asst = {"code": code, "verdict": verdict[0], "vtxt": verdict[2], "overall": 75 if code == "BUY" else 50,
            "n_ok": 4, "conds": [(True, "Warunek A <test>", "x"), (False, "Warunek B", "czekaj na B")],
            "probs_ref": np.array([0.2, 0.5, 0.3]), "src_h": "24h", "risk_word": risk_word,
            "atr_d_pct": 4.0, "worst_d": -8.0, "dd90": -30.0, "best_d": 7.0}
    risk = rk.RiskAssessment(40, 60, "WAIT", {}, {})
    sc = {"stop_loss": 1950.0, "tp": [2050.0, 2100.0, 2150.0]}
    sz = {"ilość_ETH": 1.5, "wartość_pozycji_USDT": 3000.0, "maks_strata_USDT": 100.0}
    return eng.Snapshot(ok=True, price=price, data_ok=data_ok, asst=asst, risk=risk, scenario_long=sc, sizing=sz,
                        trend_labels={"1h": "▲ WZROSTOWY"}, chg24=1.2)


class FakeBot(botmod.Bot):
    def __init__(self):  # bez sieci i plików
        self.state = {}
        self.sent = []


SETTINGS = {**botmod.DEFAULT_SETTINGS}


def test_verdict_needs_confirmation(monkeypatch):
    monkeypatch.setattr(botmod, "load_bot_cfg", lambda: {**botmod.DEFAULT_BOT, "daily_hour": 99, "confirm_cycles": 2})
    b = FakeBot()
    b.detect_events(fake_snapshot("WATCH"), SETTINGS)
    assert b.detect_events(fake_snapshot("BUY"), SETTINGS) == []          # 1. cykl – jeszcze nie
    assert b.detect_events(fake_snapshot("WATCH"), SETTINGS) == []        # wróciło – brak spamu
    assert b.detect_events(fake_snapshot("BUY"), SETTINGS) == []
    ev = b.detect_events(fake_snapshot("BUY"), SETTINGS)                  # 2. cykl z rzędu – sygnał
    assert len(ev) == 1 and "SYGNAŁ" in ev[0][0]


def test_near_opportunity_heads_up_once(monkeypatch):
    monkeypatch.setattr(botmod, "load_bot_cfg", lambda: {**botmod.DEFAULT_BOT, "daily_hour": 99})
    b = FakeBot()
    low, near = fake_snapshot("WATCH"), fake_snapshot("WATCH")
    low.asst = {**low.asst, "overall": 40}
    near.asst = {**near.asst, "overall": 65}
    b.detect_events(low, SETTINGS)
    ev = b.detect_events(near, SETTINGS)
    assert any("ZBLIŻA SIĘ OKAZJA" in m for m, _ in ev)
    assert not any("ZBLIŻA" in m for m, _ in b.detect_events(near, SETTINGS))   # bez powtórek
    b.detect_events(low, SETTINGS)                                               # reset < 50%
    assert any("ZBLIŻA" in m for m, _ in b.detect_events(near, SETTINGS))


def test_entry_and_exit_signals(monkeypatch):
    monkeypatch.setattr(botmod, "load_bot_cfg", lambda: {**botmod.DEFAULT_BOT, "daily_hour": 99, "confirm_cycles": 1})
    b = FakeBot()
    assert b.detect_events(fake_snapshot("WATCH"), SETTINGS) == []  # pierwszy cykl – tylko zapamiętanie
    ev = b.detect_events(fake_snapshot("BUY"), SETTINGS)
    assert len(ev) == 1 and ev[0][1] is True
    msg = ev[0][0]
    assert "SYGNAŁ" in msg and "stop loss" in msg and "TP1" in msg and "nie porada" in msg
    assert "&lt;test&gt;" in msg  # tekst jest bezpiecznie zakodowany (HTML)
    ev2 = b.detect_events(fake_snapshot("NO"), SETTINGS)
    assert "PRZESTAŁY" in ev2[0][0] and ev2[0][1] is True
    assert b.detect_events(fake_snapshot("NO"), SETTINGS) == []  # bez zmian = brak spamu


def test_risk_change_and_data_events(monkeypatch):
    monkeypatch.setattr(botmod, "load_bot_cfg", lambda: {**botmod.DEFAULT_BOT, "daily_hour": 99})
    b = FakeBot()
    b.detect_events(fake_snapshot(risk_word="ŚREDNIE"), SETTINGS)
    ev = b.detect_events(fake_snapshot(risk_word="WYSOKIE"), SETTINGS)
    assert any("ŚREDNIE → WYSOKIE" in m and imp for m, imp in ev)
    ev = b.detect_events(fake_snapshot(data_ok=False, code="NODATA"), SETTINGS)
    assert any("nieaktualne" in m for m, _ in ev)
    ev = b.detect_events(fake_snapshot(data_ok=True), SETTINGS)
    assert any("znów aktualne" in m for m, _ in ev)


def test_daily_summary_once(monkeypatch):
    monkeypatch.setattr(botmod, "load_bot_cfg", lambda: {**botmod.DEFAULT_BOT, "daily_hour": 0})
    b = FakeBot()
    ev = b.detect_events(fake_snapshot(), SETTINGS)
    assert any("Podsumowanie dnia" in m for m, _ in ev)
    ev = b.detect_events(fake_snapshot(), SETTINGS)
    assert not any("Podsumowanie dnia" in m for m, _ in ev)


def test_commands_only_from_owner_chat(monkeypatch):
    b = FakeBot()

    class TG:
        enabled, token, chat_id = True, "T", "42"
        out = []

        def send_text(self, t):
            self.out.append(t)
            return True

    b.tg = TG()
    b.last = fake_snapshot()
    b.handle_command("/status")
    b.handle_command("/plan")
    b.handle_command("/ryzyko")
    b.handle_command("/xyz")
    assert "ETH" in b.tg.out[0] and "stop loss" in b.tg.out[1] and "Ryzyko" in b.tg.out[2] and "/pomoc" in b.tg.out[3]

    class Resp:
        ok = True

        @staticmethod
        def json():
            return {"result": [{"update_id": 5, "message": {"chat": {"id": 999}, "text": "/status"}}]}

    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    monkeypatch.setattr(botmod, "_write_json", lambda *a, **k: None)
    n = len(b.tg.out)
    b.poll_commands()
    assert len(b.tg.out) == n  # obcy czat zignorowany
    assert b.state["tg_offset"] == 6


def test_telegram_disabled_without_config(monkeypatch, tmp_path):
    from eth import alerts as al
    monkeypatch.setattr(al, "BOT_CONFIG_PATH", tmp_path / "none.json")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert al.TelegramNotifier(enabled=True).enabled is False


def test_paper_trade_opens_on_entry_signal_and_closes(monkeypatch):
    from eth import paper as pp
    store = {}
    monkeypatch.setattr(pp, "load", lambda: store.get("acc"))
    monkeypatch.setattr(pp, "save", lambda acc: store.__setitem__("acc", acc))
    monkeypatch.setattr(pp, "pop_command", lambda: None)
    monkeypatch.setattr(botmod, "load_bot_cfg", lambda: {**botmod.DEFAULT_BOT, "daily_hour": 99, "confirm_cycles": 1})
    b = FakeBot()
    b.notify = lambda text, important=False, toast_title="": b.sent.append(text)
    st = {**SETTINGS, "capital_usd": 10000.0}
    w = fake_snapshot("WATCH")
    b.detect_events(w, st)
    b.paper_step(w, st)
    assert store["acc"]["open"] is None and not b.sent  # bez sygnału – nic
    buy = fake_snapshot("BUY")
    b.detect_events(buy, st)
    b.paper_step(buy, st)
    assert store["acc"]["open"] is not None and "[NA NIBY] Kupiłem" in b.sent[-1]
    b.paper_step(fake_snapshot("BUY"), st)  # kolejny cykl BUY – bez drugiego kupna
    assert sum("Kupiłem" in m for m in b.sent) == 1
    crash = fake_snapshot("NO", price=1700.0)
    b.paper_step(crash, st)
    assert store["acc"]["open"] is None and store["acc"]["closed"][0]["reason"] == "stop loss"
    assert "Sprzedałem resztę" in b.sent[-1]
