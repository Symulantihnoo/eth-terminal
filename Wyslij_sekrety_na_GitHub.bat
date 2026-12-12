@echo off
rem Wysyla token Telegrama i ustawienia do UKRYTYCH sekretow Twojego repozytorium GitHub i wlacza bota w chmurze.
chcp 65001 >nul
"%~dp0.venv\Scripts\python.exe" "%~dp0cloud_secrets.py"
