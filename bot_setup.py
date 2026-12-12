"""Kreator konfiguracji bota Telegram – uruchom skrótem „ETH Bot - konfiguracja”.

Token wpisujesz TY (to hasło Twojego bota). Jest zapisywany tylko lokalnie w data/bot_config.json.
"""
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
CFG = ROOT / "data" / "bot_config.json"


def main() -> None:
    print("=" * 64)
    print(" ETH Bot – konfiguracja Telegrama")
    print("=" * 64)
    print("""
KROK 1. Na iPhonie zainstaluj Telegram (App Store) i załóż konto.
KROK 2. W Telegramie wyszukaj  @BotFather  (niebieski znaczek weryfikacji).
KROK 3. Napisz do niego:  /newbot
        - podaj nazwę, np.  Moj ETH Bot
        - podaj login kończący się na 'bot', np.  moj_eth_12345_bot
KROK 4. BotFather odpisze długim tokenem, np. 123456789:AAH...  – skopiuj go.
        (Na iPhonie możesz go wysłać sobie na komputer albo otworzyć Telegram Web/Desktop.)
""")
    cfg = {}
    if CFG.exists():
        try:
            cfg = json.loads(CFG.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    token = input("Wklej token bota i naciśnij Enter: ").strip()
    try:
        me = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=15).json()
    except Exception as exc:
        print(f"\n❌ Brak połączenia z Telegramem: {exc}")
        input("Enter, aby zamknąć...")
        return
    if not me.get("ok"):
        print("\n❌ Telegram nie rozpoznał tego tokenu. Sprawdź, czy skopiowałeś(-aś) całość.")
        input("Enter, aby zamknąć...")
        return
    uname = me["result"]["username"]
    print(f"\n✅ Bot rozpoznany: @{uname}")
    print(f"\nKROK 5. W Telegramie otwórz  @{uname}  i kliknij START (albo napisz /start).")
    print("        Czekam do 3 minut na Twoją wiadomość...")
    chat_id = None
    offset = 0
    deadline = time.time() + 180
    while time.time() < deadline and chat_id is None:
        try:
            r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                             params={"offset": offset, "timeout": 20}, timeout=30).json()
        except Exception:
            time.sleep(3)
            continue
        for u in r.get("result", []):
            offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if msg.get("chat", {}).get("type") == "private":
                chat_id = str(msg["chat"]["id"])
                who = msg.get("from", {}).get("first_name", "")
                print(f"✅ Odebrano wiadomość od: {who}")
                break
    if chat_id is None:
        print("\n❌ Nie dostałem wiadomości. Uruchom kreator ponownie i kliknij START u swojego bota.")
        input("Enter, aby zamknąć...")
        return
    # potwierdzamy odebrane aktualizacje, żeby bot nie odpowiadał na stare /start
    requests.get(f"https://api.telegram.org/bot{token}/getUpdates", params={"offset": offset}, timeout=15)
    cfg.update({"telegram_token": token, "telegram_chat_id": chat_id, "telegram_enabled": True})
    cfg.setdefault("interval_min", 5)
    cfg.setdefault("daily_hour", 9)
    cfg.setdefault("windows_toasts", True)
    CFG.parent.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                  json={"chat_id": chat_id, "text": "✅ ETH Bot połączony! Od teraz tu będą przychodzić powiadomienia. "
                                                    "Wpisz /pomoc, aby zobaczyć komendy."}, timeout=15)
    print("\n✅ Gotowe! Zapisano konfigurację (tylko na tym komputerze).")
    print("   Sprawdź Telegram – powinna przyjść wiadomość testowa.")
    print("   Teraz uruchom skrót  „ETH Bot - start”  (albo zrestartuj komputer, jeśli włączony jest autostart).")
    input("\nEnter, aby zamknąć...")


if __name__ == "__main__":
    sys.exit(main())
