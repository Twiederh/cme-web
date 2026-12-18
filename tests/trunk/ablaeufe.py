"""Abläufe TK1–TK8: Leitungen vor der CME (Kamailio mit ANLAGE=cme, Weg 1). Läuft im Netzwerkraum der Ersatz-CME
(Adresse .10): das Test-Telefon spielt die CME bei Anrufen nach draußen, die Ersatz-CME (Asterisk) nimmt Anrufe von
draußen an. Start über los.sh. ROT=1 lässt das Eintragen der Leitungen weg (dann muss alles scheitern)."""
import json
import os
import socket
import sys
import time
import traceback
import urllib.error
import urllib.request

from sipclient import Phone

NETZ = os.environ["NETZ"]
HOST = f"{NETZ}.20"
CME, GIGANETZ, EASYBELL, FREMD = f"{NETZ}.10", f"{NETZ}.30", f"{NETZ}.31", f"{NETZ}.40"
KENNWORT = os.environ["KONTO_KENNWORT"]
TON = 0x5B
SCENARIOS = {}

EASY = {"id": 1, "name": "easybell", "server": EASYBELL, "port": 5060, "transport": "udp", "anmeldung": False,
        "vorwahl": "30", "nummern": ["+4930555100", "+493055520X"], "format": "plus", "gerufen": "ruri",
        "absender": ["from", "pai"], "aktiv": True}
GIGA = {"id": 2, "name": "giganetz", "server": GIGANETZ, "port": 5060, "transport": "udp", "anmeldung": True,
        "benutzer": "gnkonto", "kennwort": KENNWORT, "vorwahl": "6187", "nummern": ["+496187999100"],
        "format": "nullnull", "gerufen": "fest", "absender": ["from", "ppi"], "aktiv": True}


class Fehler(Exception):
    pass


def check(ok, text: str) -> None:
    if not ok:
        raise Fehler(text)


def scenario(f):
    SCENARIOS[f.__name__.split("_")[0].upper()] = f
    return f


def warten(f, text: str, sekunden: float = 20):
    ende = time.time() + sekunden
    while not (w := f()):
        check(time.time() < ende, text)
        time.sleep(0.3)
    return w


def ruf(methode: str, pfad: str, daten=None):
    req = urllib.request.Request(f"http://{HOST}:8080{pfad}", method=methode,
                                 data=json.dumps(daten).encode() if daten is not None else None,
                                 headers={"Content-Type": "application/json", "X-CME-Request": "1"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise Fehler(f"{methode} {pfad}: {e.code} {e.read()[:200]!r}")


def ami(host: str, *aktionen: str) -> str:
    with socket.create_connection((host, 5038), 5) as s:
        s.sendall("".join(a + "\r\n\r\n" for a in (
            f"Action: Login\r\nUsername: amt\r\nSecret: {os.environ['AMI_SECRET']}\r\nEvents: off", *aktionen,
            "Action: Logoff")).encode())
        out = b""
        while data := s.recv(65536):
            out += data
    return out.decode("utf-8", "replace")


def db(host: str, familie: str) -> dict[int, list[str]]:
    """AstDB-Einträge <familie>/<n> = a|b|c als {n: [a, b, c]}"""
    aus = {}
    for z in ami(host, f"Action: Command\r\nCommand: database show {familie}").splitlines():
        z = z.removeprefix("Output:").strip()
        if z.startswith(f"/{familie}/"):
            k, _, w = z.partition(":")
            # Asterisk schreibt den Codec als "(g722)"
            aus[int(k.rsplit("/", 1)[1])] = [x.strip("()") for x in w.strip().split("|")]
    return aus


def neu(host: str, familie: str, vorher: dict):
    return lambda: next((w for k, w in sorted(db(host, familie).items()) if k not in vorher), None)


def anbieter_ruft(host: str, kanal: str, von: str, ruf_nr: int) -> None:
    """Anbieter ruft die Anlage an, spielt nach dem Annehmen 4 s Ton und merkt sich die empfangenen Pakete"""
    ami(host, f"Action: Originate\r\nChannel: {kanal}\r\nContext: ab\r\nExten: s\r\nPriority: 1\r\nAsync: true\r\n"
              f"Timeout: 20000\r\nCallerID: <{von}>\r\nVariable: RUF={ruf_nr}")


def cme_telefon() -> Phone:
    return Phone("cme", "cme", "", (HOST, 5065), HOST, CME, 0, TON)


def leitungen(ablehnen: bool = False) -> None:
    ruf("PUT", "/api/trunk", {"leitungen": [EASY, GIGA], "standard": 1, "ablehnen": ablehnen})


def raus(p: Phone, ziel: str, absender: str, ppi: bool = True):
    extra = (f"P-Preferred-Identity: <sip:{absender}@{CME}>",) if ppi else ()
    d = p.call(ziel, extra=extra, von="" if ppi else absender)
    warten(lambda: d.state != "ringing", f"{ziel}: keine Antwort", 15)
    return d


def einrichten() -> None:
    warten(lambda: _geht(lambda: ruf("GET", "/api/trunk")), "cme-web antwortet nicht", 120)
    if os.environ.get("ROT"):
        return
    leitungen()
    # Kamailio startet mit der ersten Leitung neu (WITH_TRUNK): erst dann antwortet 5065 auf OPTIONS der CME
    warten(_trunk_offen, "Kamailio: Trunk-Port 5065 antwortet nicht", 90)


def _geht(f) -> bool:
    try:
        f()
        return True
    except Exception:
        return False


def _trunk_offen() -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((CME, 0))
    s.settimeout(1)
    p = s.getsockname()[1]
    s.sendto((f"OPTIONS sip:{HOST}:5065 SIP/2.0\r\nVia: SIP/2.0/UDP {CME}:{p};branch=z9hG4bKprobe{time.time_ns()}\r\n"
              f"From: <sip:cme@{CME}>;tag=1\r\nTo: <sip:{HOST}>\r\nCall-ID: probe{time.time_ns()}\r\n"
              "CSeq: 1 OPTIONS\r\nMax-Forwards: 70\r\nContent-Length: 0\r\n\r\n").encode(), (HOST, 5065))
    try:
        return s.recv(4096).startswith(b"SIP/2.0 200")
    except socket.timeout:
        return False
    finally:
        s.close()


def protokoll() -> str:
    try:
        os.unlink("/ergebnis/log")
    except FileNotFoundError:
        pass
    print("LOG", flush=True)
    warten(lambda: os.path.exists("/ergebnis/log"), "Protokoll nicht abgelegt", 30)
    return open("/ergebnis/log", encoding="utf-8", errors="replace").read()


@scenario
def tk1_anmeldung():
    """giganetz meldet sich über Kamailio an"""
    st = warten(lambda: (s := ruf("GET", "/api/trunk/status")["status"]).get("2") == "angemeldet" and s,
                "giganetz nicht angemeldet", 60)
    check(st.get("1") == "ohne Anmeldung", f"easybell: {st.get('1')}")


@scenario
def tk2_easybell_herein():
    """easybell ruft national an: die CME bekommt E.164 in R-URI und From, G.722, Ton in beide Richtungen"""
    vorher = db(CME, "cme")
    anbieter_ruft(EASYBELL, f"PJSIP/anlage/sip:030555100@{HOST}:5080", "06187555222", 2)
    w = warten(neu(CME, "cme", vorher), "kein Anruf bei der CME", 20)
    check(w == ["+4930555100", "+496187555222", "g722"], f"CME sah {w}")
    rx = warten(lambda: db(CME, "cmerx") and db(EASYBELL, "rx").get(2) and db(CME, "cmerx"), "Gespräch endet nicht", 20)
    cme_rx, amt_rx = int(max(rx.items())[1][0] or 0), int(db(EASYBELL, "rx")[2][0] or 0)
    check(cme_rx > 100 and amt_rx > 100, f"Ton: bei der CME {cme_rx}, beim Anbieter {amt_rx} Pakete")


@scenario
def tk3_giganetz_kontoname():
    """giganetz nennt nur den Kontonamen, Anrufer 0049…: die CME bekommt die feste Nummer und +49…"""
    vorher = db(CME, "cme")
    anbieter_ruft(GIGANETZ, "PJSIP/gnkonto", "00496187555111", 3)
    w = warten(neu(CME, "cme", vorher), "kein Anruf bei der CME", 20)
    check(w == ["+496187999100", "+496187555111", "g722"], f"CME sah {w}")


@scenario
def tk4_abgehend():
    """Leitung nach dem Absender: easybell, giganetz (Digest), unbekannt → Standardleitung, ablehnen mit 110"""
    p = cme_telefon()
    try:
        for ziel, absender, ppi, amt, nr, von in (
                ("+491701234567", "+4930555100", True, EASYBELL, "+491701234567", "+4930555100"),
                ("+491701234568", "+4930555205", True, EASYBELL, "+491701234568", "+4930555205"),
                ("+491701234569", "+496187999100", False, GIGANETZ, "00491701234569", "6187999100"),
                ("+491701234570", "+4989111222", True, EASYBELL, "+491701234570", "+4930555100")):
            vorher = db(amt, "amt")
            d = raus(p, ziel, absender, ppi)
            check(d.status == 200, f"{absender} → {ziel}: {d.status}")
            # Medien über rtpengine: die Antwort nennt Kamailios Adresse, nicht die des Anbieters
            check(d.remote_rtp and d.remote_rtp[0] == HOST, f"{ziel}: Medien an {d.remote_rtp}, nicht über rtpengine")
            w = warten(neu(amt, "amt", vorher), f"{ziel}: nicht beim Anbieter {amt}", 10)
            check(w[0] == nr, f"{ziel}: Anbieter sah Nummer {w[0]}")
            check(w[1].endswith(von), f"{absender}: Anbieter sah Absender {w[1]}")
            check(TON in d.hears(), f"{ziel}: kein Echo")
            d.hangup()
        leitungen(ablehnen=True)
        try:
            def abgelehnt():
                d = raus(p, "+491701234571", "+4989111222")
                if d.status == 200:
                    d.hangup()
                    time.sleep(2)
                return d.status == 403
            warten(abgelehnt, "unbekannter Absender nicht abgelehnt", 45)
            vorher = db(EASYBELL, "amt")
            d = raus(p, "110", "+4989111222")
            check(d.status == 200, f"110 mit ablehnen: {d.status}")
            w = warten(neu(EASYBELL, "amt", vorher), "110 nicht beim Anbieter", 10)
            check(w[0] == "110", f"110: Anbieter sah {w[0]}")
            d.hangup()
        finally:
            leitungen()
    finally:
        p.close()


@scenario
def tk5_fremde_adressen():
    """fremde Adresse: Trunk-Port 5065 schweigt, 5080 antwortet 403 und schreibt eine F2B-Zeile"""
    def probe(port: int) -> str:
        with urllib.request.urlopen(f"http://{FREMD}:8099/?port={port}", timeout=15) as r:
            return r.read().decode()
    a = probe(5065)
    check(a == "keine Antwort", f"5065 von fremder Adresse: {a}")
    a = probe(5080)
    check(a.startswith("SIP/2.0 403"), f"5080 von fremder Adresse: {a}")
    log = protokoll()
    check(any("F2B:" in z and FREMD in z for z in log.splitlines()), "keine F2B-Zeile für die fremde Adresse")
    check(not any("F2B:" in z and (EASYBELL in z or GIGANETZ in z) for z in log.splitlines()),
          "F2B-Zeile für einen Anbieter")


@scenario
def tk6_halten_video_255():
    """CME hält mit m=video 0 RTP/AVP 255: 200, danach weiter Ton"""
    p = cme_telefon()
    try:
        d = raus(p, "+491701234580", "+4930555100")
        check(d.status == 200, f"Anruf: {d.status}")
        check(TON in d.hears(), "kein Echo vor dem Halten")
        r = p.in_dialog(d, "INVITE", d.sdp(hold=True) + "m=video 0 RTP/AVP 255\r\n")
        check(r.status == 200, f"Halten mit Video 255: {r.status}")
        d.media(r.body)
        check(d.resume() == 200, "Fortsetzen")
        check(TON in d.hears(), "kein Echo nach dem Halten")
        d.hangup()
    finally:
        p.close()


@scenario
def tk7_anonym():
    """anonymer Anrufer: From-Benutzer anonymous bei der CME"""
    vorher = db(CME, "cme")
    anbieter_ruft(EASYBELL, f"PJSIP/anlage/sip:+4930555201@{HOST}:5080", "anonymous", 7)
    w = warten(neu(CME, "cme", vorher), "kein Anruf bei der CME", 20)
    check(w[:2] == ["+4930555201", "anonymous"], f"CME sah {w}")


@scenario
def tk8_kein_kennwort():
    """das Kennwort des Kontos steht nirgends in den Protokollen von Kamailio und cme-web"""
    log = protokoll()
    teile = [KENNWORT] + [t for t in KENNWORT.replace(":", " ").split() if len(t) >= 8]
    for t in teile:
        check(t not in log, "Kennwort (oder ein Teil) im Protokoll")
    check("gnkonto" in log or "Leitung" in log, "Protokoll leer?")


def main(namen: list[str]) -> int:
    auswahl = [n.upper() for n in namen] or sorted(SCENARIOS, key=lambda n: int(n[2:]))
    try:
        einrichten()
    except Exception as e:
        print(f"Einrichten FEHLER: {e}", flush=True)
        return 1
    fehler = 0
    for n in auswahl:
        t = time.time()
        try:
            SCENARIOS[n]()
            print(f"{n} ok ({time.time() - t:.0f} s)", flush=True)
        except Fehler as e:
            fehler += 1
            print(f"{n} FEHLER: {e}", flush=True)
        except Exception:
            fehler += 1
            print(f"{n} FEHLER:\n{traceback.format_exc()}", flush=True)
    print(f"{len(auswahl) - fehler}/{len(auswahl)} ok", flush=True)
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
