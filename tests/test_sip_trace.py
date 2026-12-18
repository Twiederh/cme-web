"""SIP-Trace, Kern (sip_trace.py): HEP, Zuordnung, Speicher, Gesprächsliste, pcap.
Start: tests/run.sh test_sip_trace"""
import os, random, socket, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"
import sip_trace as T


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def chunk(typ: int, wert: bytes) -> bytes:
    return struct.pack("!HHH", 0, typ, 6 + len(wert)) + wert


def hep(src="192.168.1.50", sport=5062, dst="192.168.1.10", dport=5062, payload="", proto=17,
        sek=1_800_000_000, usek=123456, typ=1) -> bytes:
    body = (chunk(1, b"\x02") + chunk(2, bytes([proto])) + chunk(3, socket.inet_aton(src))
            + chunk(4, socket.inet_aton(dst)) + chunk(7, struct.pack("!H", sport)) + chunk(8, struct.pack("!H", dport))
            + chunk(9, struct.pack("!I", sek)) + chunk(10, struct.pack("!I", usek)) + chunk(11, bytes([typ]))
            + chunk(12, struct.pack("!I", 2001)) + chunk(15, payload.encode()))
    return b"HEP3" + struct.pack("!H", 6 + len(body)) + body


def sip(erste: str, call_id="abc@x", cseq="1 INVITE", extra: str = "") -> str:
    return (f"{erste}\r\nVia: SIP/2.0/UDP 192.168.1.50:5062;branch=z9hG4bK1\r\nFrom: <sip:21@anlage>;tag=a\r\n"
            f"To: <sip:22@anlage>\r\nCall-ID: {call_id}\r\nCSeq: {cseq}\r\n{extra}Content-Length: 0\r\n\r\n")


INVITE = sip("INVITE sip:22@anlage SIP/2.0")


# ---------------- Task 1: HEP und Nachricht ----------------

def test_invite():
    n = T.hep_lesen(hep(payload=INVITE))
    check(n is not None, "INVITE gelesen")
    check(n.quelle == "192.168.1.50:5062" and n.ziel == "192.168.1.10:5062", f"Adressen {n.quelle} {n.ziel}")
    check(n.transport == "udp", n.transport)
    check(n.methode == "INVITE" and n.status is None, f"{n.methode} {n.status}")
    check(n.call_id == "abc@x", n.call_id)
    check(abs(n.zeit - (1_800_000_000 + 0.123456)) < 1e-6, f"Zeit {n.zeit}")
    check(n.erste_zeile == "INVITE sip:22@anlage SIP/2.0", n.erste_zeile)


def test_antwort():
    n = T.hep_lesen(hep(payload=sip("SIP/2.0 180 Ringing")))
    check(n.status == 180 and n.methode == "INVITE", f"{n.status} {n.methode}")


def test_kurzformen():
    text = "BYE sip:22@anlage SIP/2.0\r\nf: <sip:21@anlage>;tag=a\r\ni: kurz\r\nCSeq: 2 BYE\r\n\r\n"
    n = T.hep_lesen(hep(payload=text))
    check(n.call_id == "kurz", n.call_id)
    check(n.kopf("from") == ["<sip:21@anlage>;tag=a"], str(n.kopf("from")))
    check(n.kopf("FROM") == n.kopf("f"), "Groß/Klein und Kurzform")


def test_tcp():
    check(T.hep_lesen(hep(payload=INVITE, proto=6)).transport == "tcp", "TCP")
    check(T.hep_lesen(hep(payload=INVITE, proto=6, dport=5061)).transport == "tls", "TLS an 5061")
    check(T.hep_lesen(hep(payload=INVITE, proto=6, sport=5061)).transport == "tls", "TLS von 5061")


def test_nicht_sip():
    check(T.hep_lesen(hep(payload="POST /RPC HTTP/1.1\r\nHost: x\r\n\r\n")) is None, "HTTP verworfen")
    check(T.hep_lesen(hep(payload=INVITE, typ=11)) is None, "HEP-Typ ≠ SIP verworfen")
    check(T.hep_lesen(hep(payload=INVITE, dport=5069)) is None, "Port 5069 verworfen")
    check(T.hep_lesen(hep(payload=INVITE, sport=5069)) is None, "Port 5069 (Quelle) verworfen")


def test_kaputt():
    gut = hep(payload=INVITE)
    faelle = [b"", b"HEP3", gut[:4] + struct.pack("!H", len(gut) + 50) + gut[6:], gut[:6] + struct.pack("!HHH", 0, 1, 0),
              gut[:20], b"HEP2" + gut[4:]]
    rnd = random.Random(1)
    faelle += [bytes(rnd.randrange(256) for _ in range(200)) for _ in range(20)]
    faelle += [b"HEP3" + bytes(rnd.randrange(256) for _ in range(200)) for _ in range(20)]
    for f in faelle:
        try:
            r = T.hep_lesen(f)
        except Exception as e:  # noqa: BLE001
            check(False, f"Ausnahme bei {f[:12]!r}: {e!r}")
        check(r is None, f"kaputt verworfen: {f[:12]!r}")


def test_jsonl():
    n = T.hep_lesen(hep(payload=INVITE, proto=6, dport=5061))
    check(T.aus_dict(T.als_dict(n)) == n, "JSONL hin und zurück")
    check(set(T.als_dict(n)) == {"z", "q", "d", "t", "x"}, str(T.als_dict(n).keys()))


# ---------------- Task 2: Zuordnung ----------------

KAM, AST, AMT = "172.30.77.1", "172.30.77.10", "172.30.77.40"
EIGENE = {KAM, AST}


def nachricht(quelle, ziel, text, zeit=1_800_000_000.0, transport="udp"):
    return T.Nachricht(zeit, quelle, ziel, transport, text)


def req(methode, ruri, call_id, von="21", an="22", extra="", to_tag=""):
    tt = f";tag={to_tag}" if to_tag else ""
    return (f"{methode} {ruri} SIP/2.0\r\nFrom: <sip:{von}@anlage>;tag=a\r\nTo: <sip:{an}@anlage>{tt}\r\n"
            f"Call-ID: {call_id}\r\nCSeq: 1 {methode}\r\n{extra}Content-Length: 0\r\n\r\n")


def resp(status, call_id, methode="INVITE"):
    return (f"SIP/2.0 {status} X\r\nFrom: <sip:21@anlage>;tag=a\r\nTo: <sip:22@anlage>;tag=b\r\n"
            f"Call-ID: {call_id}\r\nCSeq: 1 {methode}\r\nContent-Length: 0\r\n\r\n")


def geraet(**kw):
    d = dict(art="geraet", id="laba", name="LABa", geraet="laba", adressen={"192.168.1.50:5062"})
    d.update(kw)
    return T.Ziel(**d)


def gespeichert(z, n):
    return [(x.call_id, b) for x, b in z.pruefen(n)]


def test_geraet_adresse():
    z = T.Zuordnung(geraet(), EIGENE)
    r = gespeichert(z, nachricht("192.168.1.50:5062", f"{KAM}:5062", req("REGISTER", "sip:anlage", "reg1")))
    check(r == [("reg1", None)], f"REGISTER vom Gerät: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.1.50:5062", resp(200, "reg1", "REGISTER")))
    check(r == [("reg1", None)], f"200 an das Gerät: {r}")
    r = gespeichert(z, nachricht("192.168.1.51:5062", f"{KAM}:5062", req("REGISTER", "sip:anlage", "reg2")))
    check(r == [], f"anderes Gerät: {r}")


def test_gleiche_ip():
    z = T.Zuordnung(geraet(), EIGENE)
    r = gespeichert(z, nachricht("192.168.1.50:5070", f"{KAM}:5062", req("REGISTER", "sip:anlage", "reg3", von="22")))
    check(r == [], f"gleiche IP, anderer Port: {r}")


def test_auth_lernt():
    z = T.Zuordnung(geraet(), EIGENE)
    auth = 'Authorization: Digest username="LABa", realm="anlage", response="x"\r\n'
    r = gespeichert(z, nachricht("1.2.3.4:40000", f"{KAM}:5061", req("REGISTER", "sip:anlage", "r4", extra=auth)))
    check(r == [("r4", None)], f"Anmeldename trifft: {r}")
    r = gespeichert(z, nachricht("1.2.3.4:40000", f"{KAM}:5061", req("INVITE", "sip:22@anlage", "i4")))
    check(r == [("i4", None)], f"gelernte Adresse trifft: {r}")


def test_call_id_folgt():
    z = T.Zuordnung(geraet(), EIGENE)
    gespeichert(z, nachricht("192.168.1.50:5062", f"{KAM}:5062", req("INVITE", "sip:22@anlage", "c5")))
    for t in (req("ACK", "sip:22@anlage", "c5"), req("BYE", "sip:22@anlage", "c5")):
        r = gespeichert(z, nachricht(f"{AST}:5080", f"{KAM}:5064", t))
        check(r == [("c5", None)], f"Folgenachricht ohne Merkmal: {r}")


def test_geraet_kopfzeile():
    z = T.Zuordnung(geraet(), EIGENE)
    r = gespeichert(z, nachricht(f"{KAM}:5064", f"{AST}:5080",
                                 req("INVITE", "sip:22@x", "c6", extra="X-CME-Geraet: LABa\r\n")))
    check(r == [("c6", None)], f"X-CME-Geraet: {r}")


def test_standort_proxy_trifft_nicht():
    z = T.Zuordnung(geraet(adressen=set(), proxys={"10.99.0.2"}, quellen={"st1/172.30.83.21:5060"}), EIGENE)
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s1")))
    check(r == [], f"Proxy ohne Merkmal: {r}")
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060",
                                 req("REGISTER", "sip:anlage", "s2", extra="X-CME-Quelle: st1/172.30.83.21:5060\r\n")))
    check(r == [("s2", None)], f"X-CME-Quelle: {r}")
    auth = 'Authorization: Digest username="laba", response="x"\r\n'
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s3", extra=auth)))
    check(r == [("s3", None)], f"Anmeldename über den Proxy: {r}")
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s4")))
    check(r == [], f"Proxy-Adresse nicht gelernt: {r}")
    z2 = T.Zuordnung(geraet(adressen={"10.99.0.2:5060"}, proxys={"10.99.0.2"}), EIGENE)
    r = gespeichert(z2, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s5")))
    check(r == [], f"Proxy-Adresse in adressen trifft trotzdem nicht: {r}")


def test_leitung():
    ziel = T.Ziel(art="leitung", id="2", name="Amt", leitung="2", anbieter={AMT}, kuerzel={"x7k"})
    z = T.Zuordnung(ziel, EIGENE)
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AMT}:5060", req("REGISTER", f"sip:{AMT}", "l1")))
    check(r == [("l1", None)], f"REGISTER an den Anbieter: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+496187999@amt", "l2", extra=f"Route: <sip:{KAM}:5064;lr;cme-ln=2>\r\n")))
    check(r == [("l2", None)], f"cme-ln: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082", req("INVITE", "sip:konto@x;line=x7k", "l3")))
    check(r == [("l3", None)], f"line-Kürzel: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+49@amt", "l4", von="23", an="+4930111", extra=f"Route: <sip:{KAM}:5064;lr;cme-ln=23>\r\n")))
    check(r == [], f"cme-ln=23 ist nicht 2: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082", req("INVITE", "sip:x@y", "l5",
                                                                     extra="X-CME-Amt-Leitung: 2\r\n")))
    check(r == [("l5", None)], f"X-CME-Amt-Leitung: {r}")


def test_verbunden():
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    gespeichert(z, nachricht("192.168.1.50:5062", f"{KAM}:5062",
                             req("INVITE", "sip:061874191283@anlage", "tel", an="061874191283"), t0))
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+4961874191283@amt", "ast", von="+496187999", an="+4961874191283"),
                                 t0 + 1))
    check(r == [("ast", "tel")], f"Asterisk-Abschnitt verbunden: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AMT}:5060", resp(200, "ast"), t0 + 2))
    check(r == [("ast", "tel")], f"Folgenachricht des verbundenen Abschnitts: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+4961874191283@amt", "spaet", an="+4961874191283"), t0 + 7))
    check(r == [], f"7 s später nicht verbunden: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+4930123456@amt", "fremd", von="+4930999", an="+4930123456"),
                                 t0 + 1))
    check(r == [], f"ohne gemeinsame Nummer nicht verbunden: {r}")


def test_verbunden_rueckwaerts():
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    r = gespeichert(z, nachricht(f"{AST}:5080", f"{KAM}:5064",
                                 req("INVITE", "sip:21@anlage", "vorher", von="+491701234567", an="21"), t0))
    check(r == [], f"noch kein Treffer: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.1.50:5062",
                                 req("INVITE", "sip:21@192.168.1.50", "vorher", von="+491701234567", an="21"), t0 + 0.1))
    check(r == [("vorher", None), ("vorher", None)], f"Treffer holt den eigenen Anfang aus dem Puffer: {r}")
    z = T.Zuordnung(geraet(), EIGENE)
    gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082",
                             req("INVITE", "sip:+4961874191283@x", "amt-ein", von="+491701234567", an="+4961874191283"),
                             t0))
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.1.50:5062",
                                 req("INVITE", "sip:21@x", "zum-tel", von="+491701234567", an="21"), t0 + 0.5))
    check(("amt-ein", "zum-tel") in r and ("zum-tel", None) in r, f"Abschnitt davor nachgetragen: {r}")


def test_puffer_verfaellt():
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082",
                             req("INVITE", "sip:+49@x", "alt", von="+491701234567", an="+4961874191283"), t0))
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.1.50:5062",
                                 req("INVITE", "sip:21@x", "neu", von="+491701234567", an="21"), t0 + T.PUFFER_S + 1))
    check(r == [("neu", None)], f"alter Puffer nicht nachgetragen: {r}")


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_") and callable(f):
            print("--", name)
            f()
    print("alle ok")
