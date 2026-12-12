"""Kreator czatu AI w bocie – uruchom skrótem „ETH Bot - konfiguracja czatu AI”.

Klucz API wpisujesz TY. Jest zapisywany tylko lokalnie w data/ai_config.json i wysyłany wyłącznie do Anthropic.
"""
import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from eth.chat import AI_CONFIG_PATH, DEFAULT_AI  # noqa: E402


def main() -> None:
    print("=" * 66)
    print(" ETH Bot – konfiguracja czatu AI (odpowiedzi na pytania w Telegramie)")
    print("=" * 66)
    print("""
Czat używa modelu Claude (firma Anthropic). To usługa PŁATNA za użycie:
  jedno pytanie kosztuje zwykle ok. 1–3 centy (ok. 5–12 gr).
  Bot ma dzienny limit pytań (domyślnie 60), żeby koszt nie urósł.

KROK 1. Wejdź na  https://console.anthropic.com  i załóż konto.
KROK 2. Billing -> doładuj konto małą kwotą (np. 5 $). Możesz też ustawić limit wydatków.
KROK 3. API Keys -> Create Key -> skopiuj klucz (zaczyna się od  sk-ant-).
        Klucz to jak hasło – nikomu go nie podawaj (ten program go nie wysyła nigdzie poza Anthropic).
""")
    cfg = {}
    if AI_CONFIG_PATH.exists():
        try:
            cfg = json.loads(AI_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cfg = {}
    print("Wklej klucz i naciśnij Enter (znaki nie będą widoczne – to normalne;")
    print("wklejanie: prawy przycisk myszy albo Ctrl+V).")
    key = getpass.getpass("Klucz API: ").strip()
    if not key.startswith("sk-ant-"):
        print("\n❌ To nie wygląda na klucz Anthropic (powinien zaczynać się od sk-ant-).")
        input("Enter, aby zamknąć...")
        return
    model = cfg.get("model", DEFAULT_AI["model"])
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=key, timeout=30.0)
        client.models.retrieve(model)  # bezpłatne sprawdzenie klucza
    except anthropic.AuthenticationError:
        print("\n❌ Anthropic nie rozpoznał tego klucza. Sprawdź, czy skopiowałeś(-aś) całość.")
        input("Enter, aby zamknąć...")
        return
    except Exception as exc:  # noqa: BLE001
        print(f"\n❌ Nie udało się sprawdzić klucza: {exc}")
        input("Enter, aby zamknąć...")
        return
    lim = input(f"\nIle pytań dziennie maksymalnie? (Enter = {cfg.get('max_per_day', DEFAULT_AI['max_per_day'])}): ").strip()
    if lim.isdigit() and int(lim) > 0:
        cfg["max_per_day"] = int(lim)
    cfg.update({"api_key": key, "model": model, "enabled": True})
    for k, v in DEFAULT_AI.items():
        cfg.setdefault(k, v)
    AI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    AI_CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n✅ Gotowe! Klucz zapisany tylko na tym komputerze (data/ai_config.json).")
    print("   Napisz teraz do swojego bota w Telegramie dowolne pytanie, np. „czy warto teraz kupić?”.")
    print("   (Bot nie wymaga restartu – nowy klucz działa od następnego pytania.)")
    input("\nEnter, aby zamknąć...")


if __name__ == "__main__":
    sys.exit(main())
