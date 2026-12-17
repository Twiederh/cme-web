"""Fremdes Gerät im Netz: reicht SIP-Pakete unter eigener Adresse weiter (Abläufe A11, A18, A19).
5099 -> Asterisk:5080, 5098 -> Asterisk:5082 (transport-leitung), 5097 -> Kamailio HOST_IP:5080 (Leitungen).
5096: Registrar eines Anbieters, der in der 200 mehrere Bindungen nennt (Ablauf A22)"""
import os
import re
import socket
import threading

# Ablaufzeiten der Attrappe: eigene Bindung 4000 s, fremde davor 60 s und dahinter 70 s
EIGEN, FREMD_VOR, FREMD_NACH = 4000, 60, 70


def registrar(port: int) -> None:
    """Beantwortet REGISTER ohne Anmeldung mit 200. Erste Contact-Kopfzeile: fremde Bindung, zweite: eigene Bindung
    und dahinter eine weitere fremde (wie ein Anbieter mit mehreren Bindungen je Konto). Abmeldung: 200 ohne Contact"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", port))
    while True:
        data, adr = s.recvfrom(65535)
        text = data.decode(errors="replace")
        if not text.startswith("REGISTER "):
            continue
        kopf = text.split("\r\n\r\n", 1)[0].split("\r\n")[1:]

        def werte(name: str, kurz: str = "") -> list:
            return [z.split(":", 1)[1].strip() for z in kopf
                    if z.split(":", 1)[0].strip().lower() in (name, kurz) and ":" in z]
        kontakt = (werte("contact", "m") or [""])[0]
        ablauf = (werte("expires") or ["3600"])[0]
        m = re.search(r";\s*expires=(\d+)", kontakt, re.I)
        if m:
            ablauf = m[1]
        kontakt = re.sub(r";\s*expires=\d+", "", kontakt, flags=re.I)
        antwort = ["SIP/2.0 200 OK"]
        antwort += [f"Via: {v}" for v in werte("via", "v")]
        antwort.append(f"From: {werte('from', 'f')[0]}")
        to = werte("to", "t")[0]
        antwort.append(f"To: {to}" if ";tag=" in to else f"To: {to};tag=fremdreg")
        antwort += [f"Call-ID: {werte('call-id', 'i')[0]}", f"CSeq: {werte('cseq')[0]}"]
        if ablauf != "0" and kontakt:
            antwort.append(f"Contact: <sip:anderes-geraet@192.0.2.7:5060>;expires={FREMD_VOR}")
            antwort.append(f"Contact: {kontakt};expires={EIGEN}, <sip:noch-eins@192.0.2.8:5060>;expires={FREMD_NACH}")
        antwort += ["Content-Length: 0", "", ""]
        s.sendto("\r\n".join(antwort).encode(), adr)


def weiterreichen(port: int, ziel: tuple) -> None:
    rest = None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", port))
    while True:
        data, adr = s.recvfrom(65535)
        if adr == ziel:
            if rest:
                s.sendto(data, rest)
        else:
            rest = adr
            s.sendto(data, ziel)


wege = [(5099, (os.environ["ZIEL"], 5080)), (5098, (os.environ["ZIEL"], 5082))]
if os.environ.get("HOST_IP"):
    wege.append((5097, (os.environ["HOST_IP"], 5080)))
threading.Thread(target=registrar, args=(5096,), daemon=True).start()
for port, ziel in wege[1:]:
    threading.Thread(target=weiterreichen, args=(port, ziel), daemon=True).start()
weiterreichen(*wege[0])
