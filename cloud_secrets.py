"""Wysyła ustawienia bota do UKRYTYCH sekretów Twojego repozytorium GitHub i włącza bota w chmurze.

Uruchamiasz TY (dwuklik: Wyslij_sekrety_na_GitHub.bat). Czyta lokalne pliki:
  data/bot_config.json  -> TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  data/ai_config.json   -> ANTHROPIC_API_KEY (jeśli jest)
  data/settings.json    -> ETH_SETTINGS (kapitał, ryzyko, opłaty, progi)
Wartości trafiają tylko do GitHuba (zaszyfrowane sekrety) – nie są wyświetlane ani zapisywane w kodzie.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
GIT_DIR = r"C:\Program Files\Git\cmd"
SETTINGS_KEYS = ("capital", "capital_ccy", "risk_pct", "fee_pct", "slip_bp", "thr_1h", "thr_4h", "thr_24h",
                 "thr_7d", "move_pct", "vol_mult", "user_levels")


def find_gh() -> str:
    p = shutil.which("gh")
    if p:
        return p
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    for c in base.glob("GitHub.cli_*/bin/gh.exe"):
        return str(c)
    sys.exit("Nie znaleziono programu GitHub CLI (gh).")


def read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def main() -> None:
    os.environ["PATH"] = GIT_DIR + os.pathsep + os.environ.get("PATH", "")
    gh = find_gh()
    bot, ai, st = read(DATA / "bot_config.json"), read(DATA / "ai_config.json"), read(DATA / "settings.json")
    secrets = {
        "TELEGRAM_BOT_TOKEN": bot.get("telegram_token", ""),
        "TELEGRAM_CHAT_ID": str(bot.get("telegram_chat_id", "")),
        "ANTHROPIC_API_KEY": ai.get("api_key", ""),
        "ETH_SETTINGS": json.dumps({k: st[k] for k in SETTINGS_KEYS if k in st}) if st else "",
    }
    if not secrets["TELEGRAM_BOT_TOKEN"] or not secrets["TELEGRAM_CHAT_ID"]:
        print("❌ Brak konfiguracji Telegrama na tym komputerze (data/bot_config.json).")
        print("   Najpierw uruchom skrót „ETH Bot - konfiguracja Telegrama”.")
        input("Enter, aby zamknąć...")
        return
    print("Wysyłam do ukrytych sekretów repozytorium na GitHubie:")
    for name, val in secrets.items():
        if not val:
            print(f"  – {name}: brak na tym komputerze, pomijam")
            continue
        r = subprocess.run([gh, "secret", "set", name], input=val, text=True, cwd=ROOT, capture_output=True)
        print(f"  {'✅' if r.returncode == 0 else '❌'} {name}" + ("" if r.returncode == 0 else f": {r.stderr.strip()}"))
        if r.returncode != 0:
            input("Enter, aby zamknąć...")
            return
    subprocess.run([gh, "workflow", "enable", "eth-bot.yml"], cwd=ROOT)
    subprocess.run([gh, "workflow", "run", "eth-bot.yml"], cwd=ROOT)
    print("\n✅ Gotowe! Bot w chmurze jest włączony i właśnie startuje pierwszy raz.")
    print("   Za 1–3 minuty na Telegramie przyjdzie wiadomość „☁️ ETH Bot działa teraz w chmurze GitHuba”.")
    input("\nEnter, aby zamknąć...")


if __name__ == "__main__":
    main()
