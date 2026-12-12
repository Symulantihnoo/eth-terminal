"""Uruchamia ETH Intelligence Terminal jako osobne okno programu.

Tryby:
* domyślny (launcher.py)        – serwer tylko dla tego komputera: 127.0.0.1:8517
* sieciowy (launcher.py --siec) – serwer dostępny w domowym Wi-Fi (np. dla iPhone'a): port 8518, z PIN-em

Zamknięcie okna kończy serwer uruchomiony przez launcher.
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LAN_MODE = "--siec" in sys.argv
PORT = 8518 if LAN_MODE else 8517
BIND = "0.0.0.0" if LAN_MODE else "127.0.0.1"
URL = f"http://127.0.0.1:{PORT}"


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    import logging
    proc = None
    if not port_open(PORT):
        proc = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", str(ROOT / "app.py"),
             "--server.port", str(PORT), "--server.address", BIND, "--server.headless", "true",
             "--browser.gatherUsageStats", "false"],
            cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(120):
            if port_open(PORT):
                break
            time.sleep(0.5)
    title = "ETH Intelligence Terminal" + (" – tryb iPhone (Wi-Fi)" if LAN_MODE else "")
    try:
        import webview  # pywebview
        logging.info("serwer gotowy=%s (%s:%s), otwieram okno", port_open(PORT), BIND, PORT)
        webview.create_window(title, URL, width=1500, height=950, min_size=(900, 600))
        webview.start()
        logging.info("okno zamknięte")
    except Exception as exc:  # noqa: BLE001
        logging.exception("pywebview niedostępne")
        print(f"Okno pywebview niedostępne ({exc}) – otwieram przeglądarkę: {URL}")
        webbrowser.open(URL)
        if proc:
            try:
                proc.wait()
            except KeyboardInterrupt:
                pass
    finally:
        if proc and proc.poll() is None:
            proc.terminate()


if __name__ == "__main__":
    import logging
    import traceback
    logging.basicConfig(filename=ROOT / "data" / "launcher.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if sys.stdout is None:  # pythonw – brak konsoli
        sys.stdout = sys.stderr = open(ROOT / "data" / "launcher.log", "a", encoding="utf-8")
    logging.info("start launchera (tryb sieciowy=%s)", LAN_MODE)
    try:
        main()
    except Exception:  # noqa: BLE001
        logging.error(traceback.format_exc())
        webbrowser.open(URL)
    logging.info("koniec launchera")
