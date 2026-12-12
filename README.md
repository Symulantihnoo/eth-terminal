# 📟 ETH Intelligence Terminal

Lokalna aplikacja analityczna dla ETH (Python + Streamlit + Plotly, interfejs po polsku).
**Nie jest poradą inwestycyjną. Nie zawiera kluczy API, nie składa zleceń, nie wykonuje przelewów.**

## Uruchomienie
* **Dwuklik:** `Uruchom_ETH_Terminal.bat` – otwiera aplikację w osobnym oknie programu
  (gdy okno nie może się otworzyć, aplikacja otwiera się w przeglądarce pod adresem http://127.0.0.1:8517).
* **Z terminala (PowerShell):**
  ```
  cd $env:USERPROFILE\eth_terminal
  .\.venv\Scripts\python.exe -m streamlit run app.py
  ```
* **Testy:** `.\.venv\Scripts\python.exe -m pytest -q`

Pierwsze uruchomienie trwa ok. 20–60 s: pobieranie historii (Coinbase) i trening modeli walk-forward.

## ✋ Zakładka „Prosta” – kupiłem, kiedy sprzedać?
Wpisujesz cenę zakupu 1 ETH (zł lub $), opcjonalnie ilość i datę. Program liczy raz plan: stop loss = zakup − 2× dzienny
ATR (4–15%), cele 1/2/3 × ta odległość + opłaty; po 1. celu stop ochronny (szczyt − 1,5× ATR, min. cena zakupu z opłatami).
Bot (`check_hold`) wysyła każdy etap raz: zapis zakupu, stop loss, cele 1–3, stop ochronny; „rozważ sprzedaż”
(na plusie + trend 1h i 4h spadkowy) najwyżej co 12 h. Zapis: `data/simple_hold.json`, logika: `eth/simple.py`.

## 🎮 Ćwiczenia na niby (symulacja, bez prawdziwych pieniędzy)
Bot prowadzi wirtualne konto (`data/paper.json`, logika `eth/paper.py`): przy potwierdzonym sygnale 🟢 „kupuje”
(ryzyko = % z ustawień, bez dźwigni), sprzedaje wg planu z zakładki „Prosta”, z prowizją i poślizgiem, po cenie
z chwili sprawdzenia (przeskok stopu = gorsza cena). Wiadomości z dopiskiem [NA NIBY]. Zakładka w aplikacji: stan konta,
porównanie z kup-i-trzymaj, historia, wstrzymanie / reset (polecenia przez `data/paper_cmd.json`, wykonuje bot).

## 💬 Czat w bocie (pytania zwykłym językiem)
Napisz do bota dowolne pytanie – odpowiada w kilka sekund (bot czeka na wiadomości metodą long-polling).
* **Z kluczem API Claude** (skrót „ETH Bot - konfiguracja czatu AI” → `data/ai_config.json`): model `claude-opus-5-5`
  (effort `low`) dostaje aktualne dane programu (`eth/chat.py: build_context`) i pamięta ostatnie 6 wymian.
  Płatne za użycie (ok. 1–3 centy za pytanie), dzienny limit `max_per_day` (domyślnie 60). `/nowy` – nowa rozmowa.
* **Bez klucza** – proste odpowiedzi na typowe pytania (cena, ryzyko, plan, warunki, mój zakup).

## 💱 Złotówki (PLN)
Kurs USD→PLN: rynkowy z Coinbase (odświeżany co 60 s), sprawdzany z oficjalnym kursem NBP (tabela A).
Przy odchyleniu > 1,5% używany jest NBP; gdy źródła nie działają – ostatni zapisany kurs z ostrzeżeniem;
bez żadnego kursu kwoty w zł są ukryte. Kapitał można wpisać w zł (panel po lewej → „Waluta kapitału”).
Kwoty w zł to przeliczenie poglądowe – bank/kantor/giełda mają własny kurs i marżę.

## iPhone (przez domowe Wi-Fi)
1. Na komputerze uruchom skrót **„ETH Terminal - iPhone (Wi-Fi)”** z pulpitu (albo `Uruchom_dla_iPhone.bat`).
2. Jeśli Windows zapyta o zaporę („Zezwól na dostęp”) – zezwól dla sieci, w której jesteś. Na koncie bez
   uprawnień administratora może być potrzebne hasło administratora.
3. W oknie programu, w panelu po lewej, rozwiń **„📱 iPhone”**: jest tam kod QR, adres i 6-cyfrowy PIN.
4. iPhone w tym samym Wi-Fi → zeskanuj kod aparatem → Safari → wpisz PIN.
5. Safari → Udostępnij → **Do ekranu początkowego** – ikona jak aplikacja.

Komputer musi być włączony, a program otwarty. Poza domem (bez tego samego Wi-Fi) to nie zadziała.
Każde połączenie spoza komputera wymaga PIN-u (5 błędnych prób = blokada 2 min). Nowy PIN: przycisk w tym samym panelu.

## 🤖 Bot powiadomień (Telegram + Windows)
Bot działa w tle, co 60 s (`interval_s`, min. 30) liczy tę samą analizę co aplikacja (`eth/engine.py`) i wysyła powiadomienie, gdy:
asystent zmieni ocenę (np. na „WARUNKI SPRZYJAJĄ KUPNU” – z planem: ilość, SL, TP1–TP3, maks. strata, ryzyko),
warunki wejścia przestaną być spełnione, Twoja zapisana pozycja dojdzie do SL/TP, rynek gwałtownie się ruszy,
zmieni się poziom ryzyka. Raz dziennie (domyślnie od 9:00) – podsumowanie. Komendy w Telegramie:
`/status`, `/plan`, `/ryzyko`, `/warunki`, `/pomoc` (bot odpowiada tylko na Twoim czacie).

* **Połączenie z Telegramem:** skrót „ETH Bot - konfiguracja Telegrama” – kreator krok po kroku (token wklejasz sam(a),
  zapisywany tylko lokalnie w `data/bot_config.json`).
* **Strażnik (autostart + automatyczne wznawianie):** zadanie „ETH Bot - straznik” w Harmonogramie zadań Windows
  (tylko dla Twojego konta, bez admina) co 5 min i po zalogowaniu sprawdza, czy bot działa, i uruchamia go,
  jeśli nie (np. po wybudzeniu z uśpienia lub awarii). Bot ma blokadę – nigdy nie działają dwie kopie.
* **Start / stop:** skróty „ETH Bot - start” (włącza strażnika i bota) / „ETH Bot - stop” (wyłącza strażnika i bota).
* Bez Telegrama bot wysyła wyskakujące powiadomienia Windows.
* Ustawienia bota w `data/bot_config.json`: `interval_s` (co ile sekund), `confirm_cycles` (ile kolejnych
  sprawdzeń musi potwierdzić zmianę oceny – ochrona przed spamem), `daily_hour`, `windows_toasts`, `telegram_enabled`.
* Wczesne ostrzeżenie „🟡 Zbliża się okazja” przy ocenie ≥ 60% (raz, do spadku poniżej 50%).
* Log: `data/bot.log`. Bot działa tylko, gdy komputer jest włączony; po przerwie wyśle informację o niej.
* Bot nie ma dostępu do giełdy ani pieniędzy – niczego nie kupuje i nie sprzedaje.

## Instalacja od zera (gdyby trzeba było odtworzyć środowisko)
```
winget install -e --id Python.Python.3.12 --scope user
cd $env:USERPROFILE\eth_terminal
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Struktura
| Plik | Zawartość |
|---|---|
| `app.py` | Dashboard (7 zakładek) |
| `launcher.py` | Okno programu (pywebview) + lokalny serwer |
| `eth/data.py` | Kraken / Coinbase, limity zapytań, walidacja, cache, wykrywanie nieaktualnych danych |
| `eth/indicators.py` | RSI, MACD, EMA, Bollinger, ATR, ADX, S/R, wybicia, anomalie wolumenu, korelacja |
| `eth/forecast.py` | Prognozy 1h/4h/24h/7d: walk-forward, purge, kalibracja, model bazowy, bootstrap |
| `eth/risk.py` | Risk Score (metoda w docstringu), scenariusze, kalkulator pozycji |
| `eth/backtest.py` | Backtest po kosztach (out-of-sample) vs kup-i-trzymaj |
| `eth/forecast_log.py` | Dziennik prognoz i rozliczanie po horyzoncie |
| `eth/alerts.py` | Silnik alertów + kanały (w aplikacji; Telegram przygotowany, wyłączony) |
| `data/` | Ustawienia, pozycje, dziennik prognoz, historia alertów, cache |

## Telegram (później)
Ustaw zmienne `TELEGRAM_BOT_TOKEN` i `TELEGRAM_CHAT_ID`, a w `app.py` utwórz
`al.AlertEngine([al.InAppNotifier(), al.TelegramNotifier(enabled=True)])`.
