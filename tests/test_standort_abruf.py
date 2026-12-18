"""Standort-Proxy: Abruf der Standortdaten (kamailio/standort_abruf.py) gegen einen örtlichen HTTP-Server"""
import importlib.util, io, contextlib, json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
d = Path(tempfile.mkdtemp())
os.environ["WG_DATA"] = str(d)
os.environ.pop("STANDORT_HTTP_ERLAUBT", None)
os.environ.pop("CA_DATEI", None)
spec = importlib.util.spec_from_file_location("standort_abruf", ROOT / "kamailio" / "standort_abruf.py")
abruf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abruf)

TOKEN = "a" * 64
GEHEIM = "Kennwort-der-Box"
antwort = {"status": 200, "koerper": json.dumps({"ok": True, "notruf": {"kennwort": GEHEIM}, "absender": {}}).encode()}
gesehen = []


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        gesehen.append((self.path, self.headers.get("Authorization")))
        if self.path == "/weiter/client/v1/standort/daten":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{srv.server_port}/fremd")
            self.end_headers()
            return
        self.send_response(antwort["status"])
        self.end_headers()
        self.wfile.write(antwort["koerper"])

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
basis = f"http://127.0.0.1:{srv.server_port}"


def kopplung(url):
    (d / "standort.json").write_text(json.dumps({"zentrale_url": url, "token": TOKEN}))


def fehler() -> str:
    try:
        abruf.abrufen()
    except RuntimeError as e:
        return str(e)
    return ""


(d / "standort.json").unlink(missing_ok=True)
check(fehler() == "standort.json fehlt oder ist unvollständig", "ohne Kopplung: Fehler, keine Datei")
check(not (d / "notruf.json").exists(), "ohne Kopplung: keine notruf.json")

# M6: ohne https:// kein Netzzugriff, außer mit der Ausnahme der Testanlage
kopplung(basis)
e = fehler()
check("nur HTTPS" in e and TOKEN not in e and not gesehen, f"http ohne Ausnahme abgelehnt, kein Netzzugriff ({e})")
check(not (d / "notruf.json").exists(), "http abgelehnt: keine notruf.json")

# „Zentrale verbindet“: http nur an die Tunneladresse der Zentrale (zentrale_wg_ip) auf Port 8091, der Tunnel verschlüsselt
srv_t = ThreadingHTTPServer(("127.0.0.1", 8091), H)
threading.Thread(target=srv_t.serve_forever, daemon=True).start()


def kopplung_t(url, zwip, wgip="127.0.0.5"):
    k = {"zentrale_url": url, "token": TOKEN}
    if zwip is not None:
        k["zentrale_wg_ip"] = zwip
    if wgip is not None:
        k["wg_ip"] = wgip
    (d / "standort.json").write_text(json.dumps(k))


for url, zwip in (("http://127.0.0.1:8091", "127.0.0.2"), ("http://127.0.0.1:8091", None), ("http://127.0.0.1:8091", ""),
                  ("http://127.0.0.1:8092", "127.0.0.1"), ("http://127.0.0.1", "127.0.0.1"),
                  ("http://tok@127.0.0.1:8091", "127.0.0.1"), ("http://127.0.0.1:8091/weiter", "127.0.0.1"),
                  ("http://127.0.0.1:8091?x=1", "127.0.0.1"), ("http://localhost:8091", "127.0.0.1"),
                  ("http://127.0.0.1:8091", "127.0.0.1/24"), ("http://127.0.0.1:8091", 5),
                  ("ftp://127.0.0.1:8091", "127.0.0.1"), ("http://127.0.0.1:08091", "127.0.0.1")):
    kopplung_t(url, zwip)
    anzahl = len(gesehen)
    e = fehler()
    check("nur HTTPS" in e and len(gesehen) == anzahl, f"http {url} (Tunnel {zwip!r}) abgelehnt, kein Netzzugriff ({e})")
# nur <WG_NETZ>.1: Zentrale im /24 der eigenen Tunneladresse und auf .1
for zwip, wgip in (("127.0.0.1", None), ("127.0.0.1", ""), ("127.0.0.1", "127.0.1.5"), ("127.0.0.1", "10.99.0.2"),
                   ("127.0.0.1", "kaputt"), ("127.0.0.2", "127.0.0.5"), ("127.0.0.1", "127.0.0.1")):
    kopplung_t(f"http://{zwip}:8091", zwip, wgip)
    anzahl = len(gesehen)
    e = fehler()
    check("nur HTTPS" in e and len(gesehen) == anzahl, f"http an {zwip} mit wg_ip {wgip!r} abgelehnt ({e})")
check(not (d / "notruf.json").exists(), "Tunnel-Fehlversuche: keine notruf.json")
for url in ("http://127.0.0.1:8091", "http://127.0.0.1:8091/"):
    kopplung_t(url, "127.0.0.1")
    abruf.abrufen()
    check(gesehen[-1] == ("/client/v1/standort/daten", f"Bearer {TOKEN}"), f"http an die Tunneladresse der Zentrale ({url})")
check((d / "notruf.json").exists(), "Tunnel: notruf.json geschrieben")
(d / "notruf.json").unlink()
srv_t.shutdown()
os.environ["STANDORT_HTTP_ERLAUBT"] = "1"

kopplung(basis + "/")
abruf.abrufen()
check(gesehen[-1] == ("/client/v1/standort/daten", f"Bearer {TOKEN}"), f"Pfad und Bearer-Token {gesehen[-1]}")
n = d / "notruf.json"
check(json.loads(n.read_text())["notruf"]["kennwort"] == GEHEIM and n.stat().st_mode & 0o777 == 0o600, "notruf.json 0600 mit Antwort")
check((d / "abruf.ok").read_text().strip()[:2] == "20", "abruf.ok mit Zeit")
vorher = n.read_bytes()

for status, koerper, text in ((401, b'{"ok": false}', "HTTP 401"), (200, b"kein json", "kein JSON"),
                              (200, b'{"ok": false}', "ohne ok")):
    antwort.update(status=status, koerper=koerper)
    e = fehler()
    check(text in e and TOKEN not in e, f"{text}: Fehler ohne Token ({e})")
    check(n.read_bytes() == vorher, f"{text}: alte notruf.json bleibt")

kopplung(basis + "/weiter")
anzahl = len(gesehen)
e = fehler()
check("HTTP 302" in e and len(gesehen) == anzahl + 1, f"Umleitung nicht befolgt ({e})")

# Kaputte Statuszeile: http.client.BadStatusLine (HTTPException, kein OSError, urllib reicht sie durch)
import socket
roh = socket.socket()
roh.bind(("127.0.0.1", 0))
roh.listen(1)


def kaputt():
    c, _ = roh.accept()
    c.recv(4096)
    c.sendall(b"HTTP/1.1 abc kaputt\r\n\r\n")
    c.close()


threading.Thread(target=kaputt, daemon=True).start()
kopplung(f"http://127.0.0.1:{roh.getsockname()[1]}")
e = fehler()
check("BadStatusLine" in e and TOKEN not in e, f"kaputte Antwort (HTTPException): RuntimeError ({e})")
check(n.read_bytes() == vorher, "kaputte Antwort: alte notruf.json bleibt")
roh.close()

kopplung("http://127.0.0.1:1")
e = fehler()
check(e.startswith("http://127.0.0.1:1:") and TOKEN not in e, f"nicht erreichbar ({e})")
check(n.read_bytes() == vorher and not list(d.glob(".*.tmp")), "keine Reste, alte Datei bleibt")

# Protokoll nennt nur Wechsel, nie Token oder Kennwort
antwort.update(status=200, koerper=json.dumps({"ok": True, "notruf": {"kennwort": GEHEIM}}).encode())
kopplung(basis)
abruf.TAKT = 0
aufrufe = iter(range(4))
echt = abruf.abrufen


def zaehlen():
    if next(aufrufe) == 3:
        raise KeyboardInterrupt
    echt()


abruf.abrufen = zaehlen
puffer = io.StringIO()
with contextlib.redirect_stdout(puffer):
    try:
        abruf.main()
    except KeyboardInterrupt:
        pass
check(puffer.getvalue().count("Abruf ok") == 1 and TOKEN not in puffer.getvalue() and GEHEIM not in puffer.getvalue(),
      f"Protokoll nur beim Wechsel, ohne Geheimnisse ({puffer.getvalue()!r})")

# Unerwarteter Fehler: main läuft weiter, Meldung nur mit Typ (kein Text, der Geheimnisse enthalten könnte)
folge = iter([ZeroDivisionError(GEHEIM), None, KeyboardInterrupt()])


def wirft():
    f = next(folge)
    if f is not None:
        raise f


abruf.abrufen = wirft
puffer = io.StringIO()
with contextlib.redirect_stdout(puffer):
    try:
        abruf.main()
    except KeyboardInterrupt:
        pass
check("unerwarteter Fehler ZeroDivisionError" in puffer.getvalue() and "Abruf ok" in puffer.getvalue()
      and GEHEIM not in puffer.getvalue(), f"unerwarteter Fehler: weiter, ohne Geheimnis ({puffer.getvalue()!r})")

# HTTP 429: nächster Versuch nach Retry-After, höchstens 300 s, ohne Angabe der normale Takt
class H429(BaseHTTPRequestHandler):
    wert = "120"

    def do_GET(self):
        self.send_response(429)
        if self.wert is not None:
            self.send_header("Retry-After", self.wert)
        self.end_headers()

    def log_message(self, *a):
        pass


srv429 = ThreadingHTTPServer(("127.0.0.1", 0), H429)
threading.Thread(target=srv429.serve_forever, daemon=True).start()
kopplung(f"http://127.0.0.1:{srv429.server_port}")
abruf.abrufen = echt
abruf.TAKT = 60
for wert, soll in (("120", 120), ("9999", 300), (None, 60), ("morgen", 60)):
    H429.wert = wert
    pausen = []
    abruf.time.sleep = lambda sek: (pausen.append(sek), (_ for _ in ()).throw(KeyboardInterrupt))[0]
    with contextlib.redirect_stdout(io.StringIO()) as aus:
        try:
            abruf.main()
        except KeyboardInterrupt:
            pass
    check(pausen == [soll] and "HTTP 429" in aus.getvalue() and TOKEN not in aus.getvalue(),
          f"429 mit Retry-After {wert}: Pause {pausen}")
srv429.shutdown()

# CA_DATEI: eigener Vertrauensanker für https (nur Installationstest)
import ssl
gegeben = []
echt_ctx = ssl.create_default_context
ssl.create_default_context = lambda *a, **k: gegeben.append(k) or echt_ctx()
os.environ["CA_DATEI"] = "/pfad/ca.pem"
abruf._oeffner()
os.environ.pop("CA_DATEI")
abruf._oeffner()
ssl.create_default_context = echt_ctx
check(gegeben == [{"cafile": "/pfad/ca.pem"}], f"CA_DATEI geht als cafile an den Kontext ({gegeben})")
check(abruf._oeffner() is abruf._OEFFNER, "ohne CA_DATEI: Standardprüfung")

# flush und fsync vor dem Umbenennen
aufrufe_fsync = []
echt_fsync = os.fsync
os.fsync = lambda fd: aufrufe_fsync.append(fd) or echt_fsync(fd)
abruf._schreiben(d / "probe", b"x", 0o600)
os.fsync = echt_fsync
check(len(aufrufe_fsync) == 1 and (d / "probe").read_bytes() == b"x", "_schreiben ruft fsync vor replace")
srv.shutdown()
print("alle Prüfungen ok")
