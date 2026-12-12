@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto :brak
start "" ".venv\Scripts\pythonw.exe" launcher.py --siec
exit /b 0

:brak
echo Brak srodowiska .venv - uruchom najpierw instalacje, instrukcja w README.md
pause
exit /b 1
