@echo off
rem Wylacza straznika (zeby nie uruchomil bota ponownie) i zatrzymuje bota.
schtasks /Change /TN "ETH Bot - straznik" /DISABLE >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' or Name='python.exe'\" | Where-Object { $_.CommandLine -like '*bot.py*' -and $_.CommandLine -notlike '*bot_setup*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo ETH Bot zatrzymany (wlacz go ponownie skrotem "ETH Bot - start").
timeout /t 3 >nul
