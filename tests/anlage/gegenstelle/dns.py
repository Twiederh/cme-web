"""Kleiner DNS-Server der Testanlage (UDP 53 der Gegenstelle): A-Einträge für die Test-Domains, sonst nichts.
Kamailio und Asterisk lesen /etc/hosts nicht (eigener Resolver), deshalb reicht extra_hosts nicht.
Namen aus DNS_NAMEN="name=ip,name=ip"; ein Name mit anderem Typ (AAAA, SRV, NAPTR) bekommt eine leere Antwort,
unbekannte Namen NXDOMAIN. Anfragen aus dem Netz draußen des Rand-Proxys (DNS_RAND_NETZ, z. B. 172.30.87.) bekommen
zuerst die Einträge aus DNS_NAMEN_RAND (dort heißen Amt und Gegenstelle anders: der Rand erreicht sie nur draußen).
Liegt /tmp/dns-rand vor (los.sh GEGENRAND, Ablauf RP3), gilt das auch für die Gegenstelle selbst: sip.anlage.test im
Record-Route des Rands ist dann wie in Wirklichkeit der Rand, nicht die Zentrale (ACK und BYE gingen sonst an der Rand
vorbei). TTL 1 s, damit das Umschalten sofort wirkt."""
import os
import socket
import struct

def _namen(text: str) -> dict:
    return {n.lower().rstrip("."): ip for n, _, ip in (e.partition("=") for e in text.split(",") if e)}


NAMEN = _namen(os.environ["DNS_NAMEN"])
RAND_NAMEN = _namen(os.environ.get("DNS_NAMEN_RAND", ""))
RAND_NETZ = os.environ.get("DNS_RAND_NETZ", "")


def antwort(anfrage: bytes, namen: dict = NAMEN) -> bytes | None:
    if len(anfrage) < 12:
        return None
    kennung, flags, anzahl = struct.unpack("!HHH", anfrage[:6])
    if flags & 0x8000 or anzahl != 1:
        return None
    i, teile = 12, []
    while i < len(anfrage) and anfrage[i]:
        teile.append(anfrage[i + 1:i + 1 + anfrage[i]].decode("ascii", "replace"))
        i += 1 + anfrage[i]
    frage = anfrage[12:i + 5]
    typ, klasse = struct.unpack("!HH", anfrage[i + 1:i + 5])
    name = ".".join(teile).lower()
    ip = namen.get(name)
    rd = flags & 0x0100
    if ip is None:
        return struct.pack("!HHHHHH", kennung, 0x8400 | rd | 3, 1, 0, 0, 0) + frage
    if typ != 1 or klasse != 1:
        return struct.pack("!HHHHHH", kennung, 0x8400 | rd, 1, 0, 0, 0) + frage
    satz = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 1, 4) + socket.inet_aton(ip)
    return struct.pack("!HHHHHH", kennung, 0x8400 | rd, 1, 1, 0, 0) + frage + satz


s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("0.0.0.0", 53))
while True:
    daten, absender = s.recvfrom(512)
    try:
        rand = RAND_NETZ and (absender[0].startswith(RAND_NETZ) or os.path.exists("/tmp/dns-rand"))
        namen = {**NAMEN, **RAND_NAMEN} if rand else NAMEN
        if a := antwort(daten, namen):
            s.sendto(a, absender)
    except Exception as e:  # noqa: BLE001 – ein kaputtes Paket darf den Dienst nicht beenden
        print("dns:", e, flush=True)
