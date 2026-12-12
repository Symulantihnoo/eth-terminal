"""Dostęp z iPhone'a / telefonu przez lokalną sieć Wi-Fi.

* Serwer w trybie sieciowym nasłuchuje na porcie 8518 (tryb tylko-komputer: 8517, wyłącznie 127.0.0.1).
* Każde połączenie spoza tego komputera musi podać PIN (6 cyfr, generowany lokalnie, zapisany w data/pin.txt).
* Aplikacja nadal tylko CZYTA publiczne dane rynkowe – nie ma kluczy, zleceń ani przelewów.
"""
from __future__ import annotations

import io
import secrets
import socket

from .data import DATA_DIR

LAN_PORT = 8518
PIN_PATH = DATA_DIR / "pin.txt"


def get_or_create_pin() -> str:
    try:
        pin = PIN_PATH.read_text(encoding="utf-8").strip()
        if pin.isdigit() and len(pin) == 6:
            return pin
    except OSError:
        pass
    pin = f"{secrets.randbelow(10 ** 6):06d}"
    PIN_PATH.write_text(pin, encoding="utf-8")
    return pin


def new_pin() -> str:
    pin = f"{secrets.randbelow(10 ** 6):06d}"
    PIN_PATH.write_text(pin, encoding="utf-8")
    return pin


def lan_ips() -> list[str]:
    """Adresy IPv4 komputera w sieci lokalnej (bez pętli zwrotnej i sieci wirtualnych 192.168.56.x)."""
    ips: set[str] = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # nic nie jest wysyłane – tylko wybór interfejsu
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # Windows: ipconfig podaje wszystkie interfejsy (Wi-Fi i kabel)
        import re
        import subprocess
        raw = subprocess.run(["ipconfig"], capture_output=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        out = raw.decode("cp852", errors="replace")
        ips.update(re.findall(r"IPv4[^:]*:\s*([\d.]+)", out))
    except Exception:  # noqa: BLE001
        pass
    good = [ip for ip in ips if not ip.startswith(("127.", "169.254.", "192.168.56."))]
    return sorted(good, key=lambda ip: (not ip.startswith("192.168."), ip))


def is_local_client(ip: str | None) -> bool:
    return ip in (None, "", "127.0.0.1", "::1", "localhost")


def qr_png(text: str) -> bytes:
    import qrcode
    img = qrcode.make(text, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
