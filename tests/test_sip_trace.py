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


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_") and callable(f):
            print("--", name)
            f()
    print("alle ok")
