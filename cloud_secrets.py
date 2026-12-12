"""Wysyła ustawienia bota do UKRYTYCH sekretów Twojego repozytorium GitHub i włącza bota w chmurze.

Uruchamiasz TY (dwuklik: skrót „ETH Bot - wyślij do chmury GitHub”). Czyta lokalne pliki:
  data/bot_config.json  -> TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  data/ai_config.json   -> ANTHROPIC_API_KEY (jeśli jest)
  data/settings.json    -> ETH_SETTINGS (kapitał, ryzyko, opłaty, progi)
Wartości trafiają tylko do GitHuba (zaszyfrowane sekrety) – nie są wyświetlane ani zapisywane w kodzie.
Przebieg (bez wartości) zapisywany w data/cloud_secrets.log.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LOG = DATA / "cloud_secrets.log"
GIT_DIR = r"C:\Program Files\Git\cmd"
SETTINGS_KEYS = ("capital", "capital_ccy", "risk_pct", "fee_pct", "slip_bp", "thr_1h", "thr_4h", "thr_24h",
                 "thr_7d", "move_pct", "vol_mult", "user_levels")


def log(msg: str) -> None:
    print(msg)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def find_gh() -> str:
    p = shutil.which("gh")
    if p:
        return p
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    for c in base.glob("GitHub.cli_*/bin/gh.exe"):
        return str(c)
    log("❌ Nie znaleziono programu GitHub CLI (gh).")
    sys.exit(1)


def read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    os.environ["PATH"] = GIT_DIR + os.pathsep + os.environ.get("PATH", "")
    gh = find_gh()
    if "--sprawdz" in sys.argv:  # test bez wysyłania czegokolwiek
        r = subprocess.run([gh, "auth", "status"], cwd=ROOT, capture_output=True, text=True)
        log(f"[sprawdz] gh znaleziony, zalogowany: {r.returncode == 0}")
        return 0
    bot, ai, st = read(DATA / "bot_config.json"), read(DATA / "ai_config.json"), read(DATA / "settings.json")
    secrets = {
        "TELEGRAM_BOT_TOKEN": bot.get("telegram_token", ""),
        "TELEGRAM_CHAT_ID": str(bot.get("telegram_chat_id", "")),
        "ANTHROPIC_API_KEY": ai.get("api_key", ""),
        "ETH_SETTINGS": json.dumps({k: st[k] for k in SETTINGS_KEYS if k in st}) if st else "",
    }
    if not secrets["TELEGRAM_BOT_TOKEN"] or not secrets["TELEGRAM_CHAT_ID"]:
        log("❌ Brak konfiguracji Telegrama na tym komputerze (data/bot_config.json).")
        print("   Najpierw uruchom skrót „ETH Bot - konfiguracja Telegrama”.")
        return 1
    if subprocess.run([gh, "auth", "status"], cwd=ROOT, capture_output=True).returncode != 0:
        print("Najpierw połączenie z Twoim kontem GitHub (jednorazowo):")
        print("  1) Za chwilę pojawi się KOD – skopiuj go (jest też w schowku).")
        print("  2) Naciśnij Enter – otworzy się strona github.com/login/device w Twojej przeglądarce.")
        print("  3) Wklej kod -> Continue -> Authorize GitHub CLI. Potem wróć tutaj.\n")
        r = subprocess.run([gh, "auth", "login", "--hostname", "github.com", "--git-protocol", "https",
                            "--web", "--scopes", "repo,workflow"], cwd=ROOT)
        if r.returncode != 0:
            log("❌ Logowanie do GitHuba nie powiodło się.")
            return 1
        log("✅ Połączono z GitHubem.\n")
    log("Wysyłam do ukrytych sekretów repozytorium na GitHubie:")
    for name, val in secrets.items():
        if not val:
            log(f"  – {name}: brak na tym komputerze, pomijam")
            continue
        r = subprocess.run([gh, "secret", "set", name], input=val, text=True, cwd=ROOT, capture_output=True)
        log(f"  {'✅' if r.returncode == 0 else '❌'} {name}" + ("" if r.returncode == 0 else f": {r.stderr.strip()}"))
        if r.returncode != 0:
            return 1
    r1 = subprocess.run([gh, "workflow", "enable", "eth-bot.yml"], cwd=ROOT, capture_output=True, text=True)
    r2 = subprocess.run([gh, "workflow", "run", "eth-bot.yml"], cwd=ROOT, capture_output=True, text=True)
    log(f"  włączenie bota: {'✅' if r1.returncode == 0 else '❌ ' + r1.stderr.strip()} · "
        f"pierwsze uruchomienie: {'✅' if r2.returncode == 0 else '❌ ' + r2.stderr.strip()}")
    print("\n✅ Gotowe! Bot w chmurze jest włączony i właśnie startuje pierwszy raz.")
    print("   Za 1–3 minuty na Telegramie przyjdzie wiadomość „☁️ ETH Bot działa teraz w chmurze GitHuba”.")
    input("\nEnter, aby zamknąć...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
