"""Einrichtungsassistent (einrichtung.py): Stand, Echotest, Umleitung von /. Start: tests/run.sh test_einrichtung"""
import os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_ANMELDUNG="offen", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
os.environ.pop("AGENT_URL", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"           # Sprachausgabe: 1 s Stille statt Piper
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")   # Spracherkennung: niemand hört dort
os.environ.setdefault("CME_SESSION_HOURS", "1")
os.environ.setdefault("CME_SECRET_KEY", "test")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import auth
import cme_web
import einrichtung
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, *a):
    try:
        f(*a)
    except einrichtung.EinrichtungFehler:
        return True
    return False


# ---------------------------------------------------------------- Stand
check([s for s, _ in einrichtung.SCHRITTE] == ["name", "anbindung", "nummern", "module", "push", "testanruf"], "Schritte in Reihenfolge")
cfg = Path(tempfile.mkdtemp())
e = einrichtung.Einrichtung(open_db(cfg))
s = e.stand()
check(set(s["schritte"].values()) == {"offen"} and len(s["schritte"]) == 6, "neu: alle offen")
check(s["abgeschlossen"] is False and s["anbindung"] is None and s["testanruf"] is None, "neu: nicht abgeschlossen, keine Wahl")
e.setzen("anbindung", "erledigt", "intern")
s = e.stand()
check(s["anbindung"] == "intern" and s["schritte"]["anbindung"] == "erledigt", "Anbindung intern")
check(open_db(cfg).get("einrichtung", {})["anbindung"] == "intern", "Dokument einrichtung: anbindung")
check(fehler(e.setzen, "x", "erledigt"), "unbekannter Schritt abgelehnt")
check(fehler(e.setzen, "name", "fertig"), "unbekannter Zustand abgelehnt")
check(fehler(e.setzen, "anbindung", "erledigt", "funk"), "unbekannte Wahl abgelehnt")
check(fehler(e.setzen, "name", "erledigt", "intern"), "Wahl nur bei der Anbindung")
check(e.stand()["schritte"]["name"] == "offen", "nach Fehler nichts geändert")
e.setzen("name", "uebersprungen")
e.abschliessen()
s = e.stand()
check(s["abgeschlossen"] is True and s["schritte"]["nummern"] == "uebersprungen" and s["schritte"]["anbindung"] == "erledigt",
      "abschliessen: offene übersprungen, erledigte bleiben")
check(open_db(cfg).get("einrichtung", {})["abgeschlossen"] is True, "Dokument einrichtung: abgeschlossen")
e.neu()
s = e.stand()
check(s["abgeschlossen"] is False and s["schritte"]["anbindung"] == "erledigt", "neu: nicht abgeschlossen, Schritte bleiben")
check(einrichtung.Einrichtung(open_db(cfg)).stand() == s, "Stand übersteht neues Objekt")

# Echotest
e.warten("EINtest", 100)
check(e.stand()["testanruf"] == {"geraet": "EINtest", "seit": 100, "echo": None}, "warten gemerkt")
check(e.echo("21", "eintest", 99) is False, "Ereignis vor dem Start zählt nicht")
check(e.echo("21", "Fremd", 101) is False, "falsches Gerät zählt nicht")
e2 = einrichtung.Einrichtung(open_db(cfg))          # cme-web neu gestartet
check(e2.stand()["testanruf"]["geraet"] == "EINtest", "Warten übersteht Neustart")
check(e2.echo("21", "eintest", 101) is True, "Echo vom richtigen Gerät")
s = e2.stand()
check(s["testanruf"]["echo"] == 101 and s["schritte"]["testanruf"] == "erledigt" and s["abgeschlossen"] is True,
      "Testanruf erledigt, abgeschlossen")
e2.warten("EINtest", 200)                            # zweimal gestartet: das alte Echo gilt nicht mehr
check(e2.stand()["testanruf"]["echo"] is None, "neuer Start setzt Echo zurück")
check(e2.echo("21", "EINTEST", 150) is False, "Echo vor dem zweiten Start zählt nicht")

cfg3 = Path(tempfile.mkdtemp())
e3 = einrichtung.Einrichtung(open_db(cfg3))
check(e3.echo("21", "eintest", 5) is False and e3.stand()["schritte"]["testanruf"] == "offen", "ohne Warten zählt nichts")
et = einrichtung.Echotest(e3)
e3.warten("EINtest", 0)
et.handle({"Event": "UserEvent", "UserEvent": "AufnahmeBeginn", "Nummer": "21", "Geraet": "EINtest"})
check(e3.stand()["testanruf"]["echo"] is None, "anderes UserEvent wirkt nicht")
et.handle({"Event": "Hangup", "Nummer": "21", "Geraet": "EINtest"})
check(e3.stand()["testanruf"]["echo"] is None, "anderes Ereignis wirkt nicht")
et.handle({"Event": "UserEvent", "UserEvent": "Echotest", "Nummer": "21", "Geraet": "EINtest"})
check(e3.stand()["testanruf"]["echo"] is not None and e3.stand()["abgeschlossen"], "UserEvent Echotest wirkt")
check(set(e3.stand()["schritte"].values()) == {"erledigt", "uebersprungen"} and e3.stand()["schritte"]["testanruf"] == "erledigt"
      and e3.stand()["schritte"]["name"] == "uebersprungen", "Echo schließt ab: offene Schritte übersprungen")

# Kaputtes Dokument: Stand neu
open_db(cfg3).put("einrichtung", ["kaputt"])
check(set(e3.stand()["schritte"].values()) == {"offen"}, "kaputtes Dokument: alles offen")


# ---------------------------------------------------------------- Web
class Ami:
    def command(self, cmd):
        return ""

    def getvar(self, *a):
        return ""

    def action(self, *a, **k):
        return {}

    def dbput(self, *a):
        pass

    def dbdel(self, *a):
        pass


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None        # keine Verbindung im Test


def neue_app(**umgebung):
    t = tempfile.mkdtemp()
    os.environ.update(VM_CONFIG_DIR=t + "/cfg", PHONEAPP_DATA_DIR=t + "/push", VM_SPOOL_DIR=t + "/spool", **umgebung)
    return cme_web.create_app(anlage_asterisk.KeineCme()), Path(t)


# Installation (AGENT_URL gesetzt, Agent nicht erreichbar: niemand hört auf Port 9)
app, t = neue_app(AGENT_URL="http://127.0.0.1:9", AGENT_TOKEN="x")
c = app.test_client()
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/einrichtung"), "Installation, offen: / → /einrichtung")
j = c.get("/api/einrichtung").get_json()
check(j["installation"] is True and [x["id"] for x in j["schritte"]] == [s for s, _ in einrichtung.SCHRITTE], "GET /api/einrichtung")
check(j["host_ip"] == "192.168.1.110", "GET /api/einrichtung: host_ip aus VM_HOST_IP")
check(j["schritte"][0]["titel"] == "Name und Zertifikat" and not any(x["erfuellt"] for x in j["schritte"]), "nichts erfüllt")
check(j["stand"]["schritte"]["name"] == "offen", "Stand dabei")
check(c.put("/api/einrichtung/schritt/x", json={"zustand": "erledigt"}).status_code == 400, "PUT unbekannter Schritt 400")
check(c.put("/api/einrichtung/schritt/name", json={"zustand": "fertig"}).status_code == 400, "PUT unbekannter Zustand 400")
check(c.put("/api/einrichtung/schritt/name", json=["x"]).status_code == 400, "PUT kaputter Körper 400")
r = c.put("/api/einrichtung/schritt/anbindung", json={"zustand": "erledigt", "wahl": "intern"})
check(r.status_code == 200 and r.get_json()["stand"]["anbindung"] == "intern", "PUT Anbindung intern")
c.put("/api/einrichtung/schritt/module", json={"zustand": "erledigt"})
(t / "push" / "tls").mkdir(parents=True)
(t / "push" / "tls" / "cert.pem").write_text("x")
(t / "push" / "apns").mkdir(parents=True)
(t / "push" / "apns" / "AuthKey.p8").write_text("x")
(t / "push" / "apns" / "apns.json").write_text('{"key_id": "ABC"}')
an = app.config["ANLAGE"]
code = c.put("/api/anlage/anschluss/21", json={"neu": True, "name": "Test", "standort": 1}).status_code
erf = {x["id"]: x["erfuellt"] for x in c.get("/api/einrichtung").get_json()["schritte"]}
check(code == 200 and erf == {"name": True, "anbindung": True, "nummern": True, "module": True, "push": True, "testanruf": False},
      f"erfüllt: Zertifikat, intern, Anschluss, Module, APNs ({erf})")

# DNS
check(c.get("/api/einrichtung/dns?name=a b").status_code == 400, "DNS: ungültiger Name 400")
check(c.get("/api/einrichtung/dns").status_code == 400, "DNS: ohne Name 400")
j = c.get("/api/einrichtung/dns?name=localhost").get_json()
check(j["ok"] and "127.0.0.1" in j["ips"] and "warnung" in j and "hinweis" in j, "DNS: localhost aufgelöst")

# Testanruf
check(c.post("/api/einrichtung/testanruf", json={"geraet": "Unbekannt"}).status_code == 400, "Testanruf: unbekanntes Gerät 400")
check(c.post("/api/einrichtung/testanruf", json={}).status_code == 400, "Testanruf: ohne Gerät 400")
open_db(t / "cfg").put("cme-phoneapp-mobile", {"EINtest": {"number": "21"}, "OhneAn": {"number": "99"}})
r = c.post("/api/einrichtung/testanruf", json={"geraet": "ohnean"})
check(r.status_code == 400 and r.get_json()["error"] == "Die Nummer des Geräts hat keinen Anschluss."
      and c.get("/api/einrichtung/testanruf").get_json()["geraet"] is None, "Testanruf: Nummer ohne Anschluss 400, nichts gemerkt")
r = c.post("/api/einrichtung/testanruf", json={"geraet": "eintest"})
check(r.status_code == 200 and r.get_json()["nummer"] == "*43", "Testanruf gestartet: *43")
j = c.get("/api/einrichtung/testanruf").get_json()
check(j["geraet"] == "EINtest" and j["echo"] is None and j["seit"] > 0, "GET testanruf: wartet auf EINtest")
# Ereignis über den gemeinsamen AMI-Strom (Halten → Mithoerer → Echotest)
an.halten.handle({"Event": "UserEvent", "UserEvent": "Echotest", "Nummer": "21", "Geraet": "Fremd"})
check(c.get("/api/einrichtung/testanruf").get_json()["echo"] is None, "AMI: fremdes Gerät zählt nicht")
an.halten.handle({"Event": "UserEvent", "UserEvent": "Echotest", "Nummer": "21", "Geraet": "EINtest"})
j = c.get("/api/einrichtung").get_json()
check(j["stand"]["testanruf"]["echo"] and j["stand"]["abgeschlossen"] and j["schritte"][-1]["erfuellt"], "AMI: Echo erkannt, abgeschlossen")
check(c.get("/").status_code == 200, "abgeschlossen: / ohne Umleitung")
r = c.post("/api/einrichtung/neu", json={})
check(r.status_code == 200 and r.get_json()["stand"]["abgeschlossen"] is False, "POST neu")
check(c.get("/").status_code == 302, "neu: / leitet wieder um")
r = c.post("/api/einrichtung/abschliessen", json={})
check(r.status_code == 200 and r.get_json()["stand"]["abgeschlossen"] is True, "POST abschliessen")
check(c.get("/").status_code == 200, "nach abschliessen: / 200")
check(c.get("/static/einrichtung.js").status_code == 200, "einrichtung.js: 200")
r = c.get("/einrichtung")
check(r.status_code == 200 and b"einrichtung.js" in r.data and b"<title>Telefonanlage" in r.data, "GET /einrichtung: Seite mit Skript und Titel")

# Ohne AGENT_URL (Testanlage): keine Umleitung, Assistent erreichbar
os.environ.pop("AGENT_URL", None)
app, t = neue_app()
c = app.test_client()
check(c.get("/").status_code == 200, "ohne AGENT_URL: / ohne Umleitung")
j = c.get("/api/einrichtung").get_json()
check(j["installation"] is False and j["stand"]["abgeschlossen"] is False, "ohne AGENT_URL: API da, installation false")

# Anmeldung mit Einmal-Passwort: Umleitung erst nach dem eigenen Passwort
os.environ.pop("CME_ANMELDUNG", None)
t = Path(tempfile.mkdtemp())
(t / "cfg").mkdir()
EP = "Abcd2345Efgh"
(t / "cfg" / auth.EINMAL_DATEI).write_text(EP + "\n")
os.environ.update(VM_CONFIG_DIR=str(t / "cfg"), PHONEAPP_DATA_DIR=str(t / "push"), VM_SPOOL_DIR=str(t / "spool"),
                  AGENT_URL="http://127.0.0.1:9", AGENT_TOKEN="x")
c = cme_web.create_app(anlage_asterisk.KeineCme()).test_client()
r = c.get("/")
check(r.status_code == 302 and "/login" in r.headers["Location"], "nicht angemeldet: / → Anmeldung")
check(c.get("/api/einrichtung").status_code == 401, "nicht angemeldet: API 401")
check(c.post("/auth/local", json={"username": "admin", "password": EP}).status_code == 200, "Einmal-Passwort angemeldet")
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/login?passwort=1"), "Einmal-Sitzung: / → Passwort setzen")
check(c.get("/api/einrichtung").status_code == 403, "Einmal-Sitzung: API 403")
check(c.post("/api/auth/passwort", json={"alt": EP, "neu": "zehn-zeichen"}).status_code == 200, "eigenes Passwort gesetzt")
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/einrichtung"), "eigenes Passwort: / → /einrichtung")
os.environ.pop("AGENT_URL", None)
os.environ["CME_ANMELDUNG"] = "offen"

# Mit CME: keine Routen
os.environ["ANLAGE"] = "cme"
app = cme_web.create_app(cme_web.DemoRouter())
c = app.test_client()
# Mit CME macht der allgemeine Fehlerbehandler (cme_web.on_error) aus jedem NotFound eine 500 – bewusst unverändert.
# Geprüft wird deshalb, dass es die Routen nicht gibt.
check(not [r.rule for r in app.url_map.iter_rules() if "einrichtung" in r.rule], "CME: keine Routen des Assistenten")
for url in ("/einrichtung", "/api/einrichtung", "/api/einrichtung/testanruf"):
    r = c.get(url)
    check(r.status_code != 200 and "Not Found" in r.get_data(as_text=True), f"CME: {url} nicht gefunden")
check(c.get("/").status_code == 200, "CME: / wie bisher")
print("alles ok")
