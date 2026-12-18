#!/usr/bin/env python3
"""Hilfen für wg.sh (Dienst wg), nur Standardbibliothek.

  wg_hilfe.py standort <standort.json>
      prüft die Kopplung und gibt „wg_ip zentrale_pub zentrale_wg_ip endpunkt“ aus; ohne Endpunkt (leer oder fehlt:
      „Zentrale verbindet“, die Zentrale baut den Tunnel auf) steht dort „-“. Der Token wird nicht gebraucht, die
      vorläufige standort.json vor der Kopplung durch den Tunnel hat noch keinen.
  wg_hilfe.py aufloesen  < peers.conf  > peers.conf
      ersetzt DNS-Namen in „Endpoint = host:port“ durch die IPv4-Adresse. Ist ein Name nicht auflösbar (oder der
      Endpoint ungültig), fällt nur diese Zeile weg (Meldung auf stderr); wg syncconf scheiterte sonst für alle Peers.
      Je Name höchstens AUFLOESEN_FRIST (3 s), danach gilt er als nicht auflösbar.
"""
import ipaddress
import json
import re
import socket
import sys
import threading

AUFLOESEN_FRIST = 3.0      # s je Name; hängendes DNS verlängert den Takt von wg.sh sonst unbegrenzt
IP = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
SCHLUESSEL = r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]="
ENDPUNKT = re.compile(r"([A-Za-z0-9.-]+):([0-9]{1,5})")
ENDPOINT_ZEILE = re.compile(r"\s*Endpoint\s*=\s*(.*?)\s*")


def standort(pfad: str) -> int:
    try:
        with open(pfad, encoding="utf-8") as f:
            d = json.load(f)
        assert isinstance(d, dict)
    except (OSError, ValueError, AssertionError):
        sys.exit("standort.json: kein gültiges JSON")
    werte = [d.get("wg_ip"), d.get("zentrale_pub"), d.get("zentrale_wg_ip")]
    muster = [IP, SCHLUESSEL, IP]
    ep = d.get("endpunkt")
    if ep in (None, ""):
        ep = "-"
    elif not (isinstance(ep, str) and ENDPUNKT.fullmatch(ep)):
        ep = None
    if ep is None or not all(isinstance(w, str) and re.fullmatch(m, w) for w, m in zip(werte, muster)):
        sys.exit("standort.json: Werte ungültig")
    print(*werte, ep)
    return 0


def _ipv4(host: str, port: str) -> str | None:
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        pass
    ergebnis = []

    def fragen():
        try:
            for *_, adr in socket.getaddrinfo(host, int(port), socket.AF_INET, socket.SOCK_DGRAM):
                ergebnis.append(adr[0])
                return
        except (OSError, UnicodeError, ValueError):
            pass

    # eigener Faden mit Frist: getaddrinfo kennt kein Zeitlimit; ein hängender Faden endet mit dem Prozess (daemon)
    t = threading.Thread(target=fragen, daemon=True)
    t.start()
    t.join(AUFLOESEN_FRIST)
    return ergebnis[0] if ergebnis else None


def aufloesen() -> int:
    for zeile in sys.stdin.read().splitlines():
        m = ENDPOINT_ZEILE.fullmatch(zeile)
        if not m:
            print(zeile)
            continue
        e = ENDPUNKT.fullmatch(m.group(1))
        ip = _ipv4(e.group(1), e.group(2)) if e and 1 <= int(e.group(2)) <= 65535 else None
        if ip is None:
            print(f"Endpoint {m.group(1)!r} nicht auflösbar oder ungültig, Peer ohne Endpoint", file=sys.stderr)
            continue
        print(f"Endpoint = {ip}:{int(e.group(2))}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "standort":
        sys.exit(standort(sys.argv[2]))
    if len(sys.argv) == 2 and sys.argv[1] == "aufloesen":
        sys.exit(aufloesen())
    sys.exit("Aufruf: wg_hilfe.py standort <datei> | aufloesen")
