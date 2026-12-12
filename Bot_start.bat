@echo off
rem Wlacza straznika (sprawdza co 5 min i po zalogowaniu, czy bot dziala) i od razu uruchamia bota.
schtasks /Change /TN "ETH Bot - straznik" /ENABLE >nul 2>&1
schtasks /Run /TN "ETH Bot - straznik" >nul 2>&1
if errorlevel 1 start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0bot.py"
echo ETH Bot uruchomiony. Za chwile przyjdzie wiadomosc na Telegramie.
timeout /t 3 >nul
