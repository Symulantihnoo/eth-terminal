"""Testy czatu w bocie (bez sieci – klient Claude podmieniony)."""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bot as botmod  # noqa: E402
from eth import chat as ch  # noqa: E402
from eth import simple as sp  # noqa: E402
from test_bot import SETTINGS, FakeBot, fake_snapshot  # noqa: E402


class FakeClient:
    def __init__(self, text="Odpowiedź **testowa** <ok>", stop="end_turn"):
        self.calls = []
        self.text, self.stop = text, stop
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        return NS(stop_reason=self.stop, content=[NS(type="thinking", thinking=""), NS(type="text", text=self.text)])


def test_context_contains_live_data_and_hold():
    s = fake_snapshot("WATCH", price=1750.0)
    hold = sp.make_hold(7300, "PLN", 0.5, 4.0, 0.4, mode="long", targets=[10000, 15000], fracs=[0.3])
    ev = sp.evaluate(hold, 1750.0, 1750.0, 4.0, {})
    fx = NS(ok=True, rate=4.0)
    c = ch.build_context(s, {**SETTINGS, "capital_txt": "10 000 $"}, fx, hold, ev)
    assert "1 750.00 USD" in c and "≈ 7 000 zł" in c
    assert "ZAKUP UŻYTKOWNIKA" in c and "10 000.00 zł" in c and "sprzedać 30%" in c
    assert "[TAK] Warunek A" in c and "[NIE] Warunek B" in c
    assert "nie wpisał" in ch.build_context(s, SETTINGS, None)


def test_ask_sends_context_keeps_short_memory_and_limit():
    fc = FakeClient()
    ai = ch.ChatAI({**ch.DEFAULT_AI, "api_key": "sk-ant-test", "max_per_day": 2, "history_turns": 1}, client=fc)
    a1 = ai.ask("czy warto kupić?", "CENA 1750")
    assert a1.startswith("Odpowiedź") and "CENA 1750" in fc.calls[0]["messages"][-1]["content"]
    kw = fc.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default" and "thinking" not in kw
    ai.ask("a ryzyko?", "CENA 1760")
    msgs = fc.calls[1]["messages"]
    assert len(msgs) == 3 and "CENA 1750" not in str(msgs[:2])  # stare dane rynkowe nie są powtarzane
    assert "limit" in ai.ask("trzecie", "x")  # dzienny limit
    assert len(fc.calls) == 2


def test_refusal_and_html_escaping():
    ai = ch.ChatAI({**ch.DEFAULT_AI, "api_key": "k"}, client=FakeClient(stop="refusal"))
    assert "nie mogę" in ai.ask("x", "y")
    assert ch.tg_html("a **b** <script>") == "a <b>b</b> &lt;script&gt;"


def test_simple_intents():
    assert ch.simple_intent("Kiedy sprzedać mój ETH?") == "hold"
    assert ch.simple_intent("jakie jest ryzyko") == "risk"
    assert ch.simple_intent("ile kosztuje eth") == "status"
    assert ch.simple_intent("opowiedz dowcip") is None


def test_bot_chat_without_key_uses_simple_answers(monkeypatch):
    monkeypatch.setattr(ch, "load_ai_config", lambda: dict(ch.DEFAULT_AI))
    b = FakeBot()
    b.last = fake_snapshot("WATCH")
    out = []
    b.tg = NS(send_text=out.append, token="T", chat_id="1", enabled=True)
    monkeypatch.setattr(botmod, "load_settings", lambda: {**SETTINGS, "capital_txt": "x"})
    b.handle_chat("jakie jest teraz ryzyko?")
    assert "Ryzyko" in out[-1]
    b.handle_chat("opowiedz dowcip")
    assert "konfiguracja czatu AI" in out[-1]


def test_bot_chat_with_key_calls_ai(monkeypatch):
    monkeypatch.setattr(ch, "load_ai_config", lambda: {**ch.DEFAULT_AI, "api_key": "sk-ant-test"})
    monkeypatch.setattr(sp, "load_hold", lambda: None)
    monkeypatch.setattr(botmod.pp, "load", lambda: None)
    monkeypatch.setattr(botmod, "load_settings", lambda: {**SETTINGS, "capital_txt": "x"})
    b = FakeBot()
    b.last = fake_snapshot("WATCH")
    out = []
    b.tg = NS(send_text=out.append, token="T", chat_id="1", enabled=True)
    b._typing = lambda: None
    fc = FakeClient()
    b.ai = ch.ChatAI({**ch.DEFAULT_AI, "api_key": "sk-ant-test"}, client=fc)
    b.handle_chat("co myślisz o rynku?")
    assert "<b>testowa</b>" in out[-1] and "nie porada" in out[-1]
    assert "Ocena asystenta" in fc.calls[0]["messages"][-1]["content"]
