"""SIP-Trace (Anlage ohne CME), Kern ohne Flask: HEPv3 lesen, Nachrichten einem Ziel (Gerät, Leitung) zuordnen,
speichern, Gespräche bilden, pcap erzeugen.

Kamailio spiegelt bei laufendem Trace jede gesendete und empfangene Nachricht per HEPv3 (Modul siptrace,
trace_mode 1) an cme-web; sip_trace_web.py nimmt sie an und schaltet den Mitschnitt. Inhalte der Nachrichten
erscheinen nie im Protokoll. Entwurf: docs/superpowers/specs/2026-12-18-sip-trace-design.md
Start der Tests: tests/run.sh test_sip_trace
"""
import ipaddress
import re
import socket
import struct
from dataclasses import dataclass

RPC_PORT = 5069                         # Kamailios JSON-RPC (HTTP): nie mitschneiden
TLS_PORT = 5061
KURZ = {"i": "call-id", "f": "from", "t": "to", "v": "via", "m": "contact", "l": "content-length",
        "k": "supported", "c": "content-type"}
RE_ANFRAGE = re.compile(r"^([A-Z]+) \S+ SIP/2\.0$")
RE_ANTWORT = re.compile(r"^SIP/2\.0 ([1-6][0-9]{2})(?: .*)?$")


@dataclass
class Nachricht:
    zeit: float                         # Epoch-Sekunden mit µs
    quelle: str                         # "ip:port"
    ziel: str
    transport: str                      # udp | tcp | tls
    text: str

    @property
    def erste_zeile(self) -> str:
        return self.text.split("\n", 1)[0].rstrip("\r")

    @property
    def status(self) -> int | None:
        m = RE_ANTWORT.match(self.erste_zeile)
        return int(m.group(1)) if m else None

    @property
    def methode(self) -> str:
        m = RE_ANFRAGE.match(self.erste_zeile)
        if m:
            return m.group(1)
        cseq = self.kopf("cseq")
        teile = cseq[0].split() if cseq else []
        return teile[1].upper() if len(teile) > 1 else ""

    @property
    def call_id(self) -> str:
        c = self.kopf("call-id")
        return c[0] if c else ""

    def koepfe(self) -> list[tuple[str, str]]:
        """Kopfzeilen bis zur ersten Leerzeile als (Name klein, ausgeschrieben; Wert), Fortsetzungen angehängt"""
        out: list[tuple[str, str]] = []
        for z in self.text.replace("\r\n", "\n").split("\n")[1:]:
            if not z.strip():
                break
            if z[:1] in (" ", "\t") and out:
                out[-1] = (out[-1][0], out[-1][1] + " " + z.strip())
                continue
            name, _, wert = z.partition(":")
            name = name.strip().lower()
            out.append((KURZ.get(name, name), wert.strip()))
        return out

    def kopf(self, name: str) -> list[str]:
        name = name.lower()
        name = KURZ.get(name, name)
        return [w for n, w in self.koepfe() if n == name]


def als_dict(n: Nachricht) -> dict:
    return {"z": n.zeit, "q": n.quelle, "d": n.ziel, "t": n.transport, "x": n.text}


def aus_dict(d: dict) -> Nachricht:
    return Nachricht(float(d["z"]), str(d["q"]), str(d["d"]), str(d["t"]), str(d["x"]))


def _adresse(ip: str, port: int) -> str:
    return f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"


def hep_lesen(daten: bytes) -> Nachricht | None:
    """Ein HEPv3-Paket -> Nachricht; alles, was kein vollständiges SIP-Paket ist, ergibt None (nie eine Ausnahme)"""
    try:
        return _hep(daten)
    except (struct.error, ValueError, UnicodeDecodeError, OSError, IndexError):
        return None


def _hep(daten: bytes) -> Nachricht | None:
    if len(daten) < 6 or daten[:4] != b"HEP3":
        return None
    laenge = struct.unpack("!H", daten[4:6])[0]
    if laenge > len(daten) or laenge < 6:
        return None
    felder: dict[int, bytes] = {}
    i = 6
    while i + 6 <= laenge:
        vendor, typ, clen = struct.unpack("!HHH", daten[i:i + 6])
        if clen < 6 or i + clen > laenge:
            return None
        if vendor == 0:
            felder[typ] = daten[i + 6:i + clen]
        i += clen
    if felder.get(11, b"\x01") != b"\x01":
        return None
    try:
        if 3 in felder and 4 in felder:
            src, dst = (socket.inet_ntop(socket.AF_INET, felder[k]) for k in (3, 4))
        else:
            src, dst = (socket.inet_ntop(socket.AF_INET6, felder[k]) for k in (5, 6))
        sport, dport = (struct.unpack("!H", felder[k])[0] for k in (7, 8))
        sek = struct.unpack("!I", felder[9])[0]
        usek = struct.unpack("!I", felder[10])[0] if 10 in felder else 0
        proto = felder[2][0]
        text = felder[15].decode("utf-8", errors="replace")
    except KeyError:
        return None
    ipaddress.ip_address(src), ipaddress.ip_address(dst)
    if RPC_PORT in (sport, dport):
        return None
    erste = text.split("\n", 1)[0].rstrip("\r")
    if not (RE_ANFRAGE.match(erste) or RE_ANTWORT.match(erste)):
        return None
    if proto == 17:
        transport = "udp"
    elif TLS_PORT in (sport, dport):
        transport = "tls"           # Kamailio meldet TLS als TCP
    else:
        transport = "tcp"
    return Nachricht(sek + usek / 1e6, _adresse(src, sport), _adresse(dst, dport), transport, text)
