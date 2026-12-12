"""Komendy zakupu w Telegramie i tryb chmury (bez sieci)."""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bot as botmod  # noqa: E402
from eth import simple as sp  # noqa: E402
from test_bot import SETTINGS, FakeBot, fake_snapshot  # noqa: E402


def _bot(monkeypatch):
    store = {}
    monkeypatch.setattr(sp, "load_hold", lambda: store.get("h"))
    monkeypatch.setattr(sp, "save_hold", lambda h: store.__setitem__("h", h))
    monkeypatch.setattr(sp, "clear_hold", lambda: store.pop("h", None))
    monkeypatch.setattr(botmod, "FX", NS(ok=True, rate=4.0))
    monkeypatch.setattr(botmod, "load_settings", lambda: {**SETTINGS, "capital_txt": "x"})
    b = FakeBot()
    b.last = fake_snapshot("WATCH", price=1800.0)  # 7200 zł
    out = []
    b.tg = NS(send_text=out.append, token="T", chat_id="1", enabled=True)
    return b, store, out


def test_num_parsing():
    assert botmod._num("7300") == 7300 and botmod._num("7300,5") == 7300.5 and botmod._num("7300zł") == 7300
    assert botmod._num("zl") is None and botmod._num("-5") is None


def test_kupilem_cele_sprzedalem(monkeypatch):
    b, store, out = _bot(monkeypatch)
    b.handle_command("/kupilem", "/kupilem")
    assert "Napisz cenę" in out[-1] and "h" not in store
    b.handle_command("/kupilem", "/kupilem 100")
    assert "podejrzanie" in out[-1] and "h" not in store
    b.handle_command("/kupilem", "/kupilem 7 300 zl")  # „7 300” = dwa tokeny -> cena 7 -> odrzucona
    assert "podejrzanie" in out[-1] and "h" not in store
    b.handle_command("/kupilem", "/kupilem 7300 zl 0.5")
    h = store["h"]
    assert h["buy"] == 7300 and h["ccy"] == "PLN" and h["amount_eth"] == 0.5 and h["mode"] == "short"
    b.handle_command("/cele", "/cele 10000 15000 18000 sl25")
    h2 = store["h"]
    assert h2["mode"] == "long" and h2["tp"] == [10000, 15000, 18000] and h2["sl_pct"] == 25
    assert h2["buy"] == 7300 and h2["bought_at"] == h["bought_at"]
    b.handle_command("/cele", "/cele 5000")  # cel poniżej ceny zakupu
    assert "co najmniej jeden cel" in out[-1] and store["h"] is h2
    b.handle_command("/cel", "/cel 12000")  # alias jednego celu
    assert store["h"]["tp"] == [12000] and store["h"]["mode"] == "long"
    b.handle_command("/kupilem", "/kupilem 1750 usd")
    assert store["h"]["ccy"] == "USD"
    b.handle_command("/sprzedalem", "/sprzedalem")
    assert "h" not in store


def test_dolki_toggle(monkeypatch):
    b, store, out = _bot(monkeypatch)
    monkeypatch.setattr(botmod, "_write_json", lambda *a, **k: None)
    b.state = {}
    b.handle_command("/dolki", "/dolki")
    assert "wyłączony" in out[-1]
    b.handle_command("/dolki", "/dolki wl")
    assert b.state["dip_on"] is True
    b.handle_command("/dołki", "/dołki wyl")
    assert b.state["dip_on"] is False


def test_cloud_config(monkeypatch):
    monkeypatch.setattr(botmod, "CLOUD", True)
    cfg = botmod.load_bot_cfg()
    assert cfg["confirm_cycles"] == 1 and cfg["windows_toasts"] is False
    monkeypatch.setenv("ETH_SETTINGS", '{"capital": 5000, "capital_ccy": "USD"}')
    monkeypatch.setattr(botmod, "SETTINGS_PATH", Path("nie_istnieje.json"))
    assert botmod.load_settings()["capital"] == 5000
