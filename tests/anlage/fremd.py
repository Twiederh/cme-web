"""Fremdes Gerät im Netz: reicht SIP-Pakete unter eigener Adresse weiter (Abläufe A11, A18, A19).
5099 -> Asterisk:5080, 5098 -> Asterisk:5082 (transport-leitung), 5097 -> Kamailio HOST_IP:5080 (Leitungen)"""
import os
import socket
import threading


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
for port, ziel in wege[1:]:
    threading.Thread(target=weiterreichen, args=(port, ziel), daemon=True).start()
weiterreichen(*wege[0])
