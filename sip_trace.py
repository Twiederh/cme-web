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
from collections import deque
from dataclasses import dataclass, field

from praesenz import normal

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


# ---------------- Zuordnung zum Ziel ----------------

PUFFER_S = 10.0         # so lange hält cme-web alle gespiegelten Nachrichten für verbundene Abschnitte im Speicher
VERBUND_S = 5.0         # Abstand der INVITEs zweier Abschnitte desselben Anrufs (Asterisk ist B2BUA)
RE_USERNAME = re.compile(r'\busername\s*=\s*"([^"]*)"', re.I)
RE_BENUTZER = re.compile(r"sips?:([^@;>\s]+)@", re.I)


@dataclass
class Ziel:
    art: str                                            # geraet | leitung
    id: str
    name: str
    geraet: str = ""                                    # Anmeldename klein
    adressen: set[str] = field(default_factory=set)     # IP:Port des Geräts
    quellen: set[str] = field(default_factory=set)      # X-CME-Quelle des Standort-Proxys: st<id>/ip:port
    leitung: str = ""
    anbieter: set[str] = field(default_factory=set)     # IPs des Anbieters
    kuerzel: set[str] = field(default_factory=set)      # line-Kürzel der Leitung
    proxys: set[str] = field(default_factory=set)       # Tunneladressen der Standort-Proxys: nie Treffer über Adresse


def _ip(adresse: str) -> str:
    ip = adresse.rsplit(":", 1)[0]
    return ip[1:-1] if ip.startswith("[") else ip


def _nummern(n: Nachricht) -> set[str]:
    out = set()
    for wert in [n.erste_zeile] + n.kopf("from") + n.kopf("to"):
        m = RE_BENUTZER.search(wert)
        if m and re.fullmatch(r"\+?[0-9]{2,}", m.group(1)):
            out.add(normal(m.group(1)))
    return out


def _erstes_invite(n: Nachricht) -> bool:
    """INVITE, das einen Dialog beginnt (To ohne Tag)"""
    to = n.kopf("to")
    return n.status is None and n.methode == "INVITE" and not (to and re.search(r";\s*tag=", to[0], re.I))


class Zuordnung:
    """Entscheidet je gespiegelter Nachricht, ob sie zum Trace gehört. Ein Treffer nimmt die ganze Call-ID auf;
    verbundene Abschnitte desselben Anrufs bei Asterisk kommen über Zeit und gemeinsame Nummer dazu."""

    def __init__(self, ziel: Ziel, eigene: set[str]):
        self.ziel = ziel
        self.eigene = set(eigene)
        self.call_ids: dict[str, str | None] = {}           # Call-ID -> Bezug (Ausgangsgespräch) oder None
        self.anfaenge: dict[str, tuple[float, set[str]]] = {}   # Ausgangsgespräche: Zeit des INVITE, Nummern
        self.puffer: deque[Nachricht] = deque()
        self.gelernt: set[str] = set()

    def ziel_setzen(self, ziel: Ziel) -> None:
        self.ziel = ziel

    # --- Treffer ---
    def _adresse_trifft(self, adresse: str) -> bool:
        ip = _ip(adresse)
        if ip in self.ziel.proxys:
            return False
        if self.ziel.art == "geraet":
            return adresse in self.ziel.adressen or adresse in self.gelernt
        return ip in self.ziel.anbieter

    def trifft(self, n: Nachricht) -> bool:
        z = self.ziel
        if self._adresse_trifft(n.quelle) or self._adresse_trifft(n.ziel):
            return True
        if z.art == "geraet":
            if any(w.strip().lower() == z.geraet for w in n.kopf("x-cme-geraet")):
                return True
            if any(w.strip() in z.quellen for w in n.kopf("x-cme-quelle")):
                return True
            for w in n.kopf("authorization") + n.kopf("proxy-authorization"):
                m = RE_USERNAME.search(w)
                if m and m.group(1).lower() == z.geraet and z.geraet:
                    if _ip(n.quelle) not in z.proxys:
                        self.gelernt.add(n.quelle)
                    return True
            return False
        ln = re.escape(z.leitung)
        if any(w.strip() == z.leitung for w in n.kopf("x-cme-amt-leitung") + n.kopf("x-cme-leitung")):
            return True
        for w in [n.erste_zeile] + n.kopf("route"):
            if re.search(rf";cme-ln={ln}(?![0-9A-Za-z])", w):
                return True
        for w in [n.erste_zeile] + n.kopf("to"):
            m = re.search(r";line=([^;>\s]+)", w)
            if m and m.group(1) in z.kuerzel:
                return True
        return False

    # --- Ablauf ---
    def _intern(self, n: Nachricht) -> bool:
        return _ip(n.quelle) in self.eigene and _ip(n.ziel) in self.eigene

    def _verbunden(self, zeit: float, nummern: set[str], ausser: str) -> str | None:
        for ci, (t, nr) in self.anfaenge.items():
            if ci != ausser and abs(t - zeit) <= VERBUND_S and nr & nummern:
                return ci
        return None

    def _aufnehmen(self, call_id: str, bezug: str | None) -> list[tuple[Nachricht, str | None]]:
        self.call_ids[call_id] = bezug
        return [(x, bezug) for x in self.puffer if x.call_id == call_id]

    def pruefen(self, n: Nachricht) -> list[tuple[Nachricht, str | None]]:
        self.puffer.append(n)
        while self.puffer and self.puffer[0].zeit < n.zeit - PUFFER_S:
            self.puffer.popleft()
        for ci in [ci for ci, (t, _) in self.anfaenge.items() if t < n.zeit - PUFFER_S - VERBUND_S]:
            del self.anfaenge[ci]
        ci = n.call_id
        if not ci:
            return []
        if ci in self.call_ids:
            bezug = self.call_ids[ci]
            if bezug is None and _erstes_invite(n) and ci not in self.anfaenge:
                self.anfaenge[ci] = (n.zeit, _nummern(n))
            return [(n, bezug)]
        if self.trifft(n):
            out = self._aufnehmen(ci, None)
            invites = [x for x, _ in out if _erstes_invite(x)]
            if invites:
                self.anfaenge[ci] = (invites[0].zeit, set().union(*(_nummern(x) for x in invites)))
                out += self._nachtragen(ci)
            return sorted(out, key=lambda e: e[0].zeit)
        if _erstes_invite(n) and self._intern(n):
            bezug = self._verbunden(n.zeit, _nummern(n), ci)
            if bezug:
                return self._aufnehmen(ci, bezug)
        return []

    def _nachtragen(self, ursprung: str) -> list[tuple[Nachricht, str | None]]:
        """Abschnitte bei Asterisk, die vor dem Treffer begannen"""
        t, nummern = self.anfaenge[ursprung]
        out = []
        kandidaten = {}
        for x in self.puffer:
            if x.call_id not in self.call_ids and x.call_id not in kandidaten and _erstes_invite(x) and self._intern(x):
                kandidaten[x.call_id] = x
        for ci, x in kandidaten.items():
            if abs(x.zeit - t) <= VERBUND_S and _nummern(x) & nummern:
                out += self._aufnehmen(ci, ursprung)
        return out
