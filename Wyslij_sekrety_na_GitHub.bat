@echo off
rem Wysyla token Telegrama i ustawienia do UKRYTYCH sekretow Twojego repozytorium GitHub i wlacza bota w chmurze.
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" cloud_secrets.py %*
if errorlevel 1 pause
