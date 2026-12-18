"""Kurznummern: API /api/kurznummern (Muster, Vorschau, Anlegen). Start: tests/run.sh test_kurznummer_api"""
import os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_ANMELDUNG="offen", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="gw.eigen.test", SIP_PUBLIC_DOMAIN="")
os.environ.pop("CME_HOST", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cme_web


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = cme_web.create_app(anlage_asterisk.KeineCme())
c = app.test_client()

PW = "Geheim-4711x"


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


s, j = put("leitung", "neu", name="Amt", art="provider", standort=1, host="sip.example.net", benutzer="konto1", kennwort=PW)
check(s == 200, f"Leitung angelegt {j}")
lid = j["id"]
s, j = put("anschluss", "21", neu=True, name="Thomas", standort=1)
check(s == 200, f"Anschluss 21 {j}")
for nr in ("+4961874191286", "+4969111286", "+4961874191287", "+4961874191078"):
    s, j = put("rufnummer", nr, neu=True, leitung=lid, ziel="21")
    check(s == 200, f"Rufnummer {nr} {j}")
s, j = put("anschluss", "287", neu=True, name="Müller", standort=1)
check(s == 200, "Anschluss 287")

j = c.get("/api/kurznummern").get_json()
check(j["muster"] == "" and len(j["liste"]) == 4 and all(not x["kurz"] for x in j["liste"]), f"Grundzustand {j}")
r = c.put("/api/kurznummern", json={"muster": "0XX"})
check(r.status_code == 400 and "Muster" in r.get_json()["error"], "ungültiges Muster 400")
r = c.put("/api/kurznummern", json={"muster": "xxx"})
check(r.status_code == 200 and c.get("/api/kurznummern").get_json()["muster"] == "XXX", "Muster gespeichert")
check(c.get("/api/anlage").get_json()["kurz_muster"] == "XXX", "Oberfläche bekommt das Muster")

v = {e["e164"]: e for e in c.post("/api/kurznummern/vorschau", json={}).get_json()["eintraege"]}
check(v["+4961874191286"] == {"e164": "+4961874191286", "kurz": "286", "fehler": ""}, f"286 frei {v}")
check("ist schon Kurznummer von +4961874191286" in v["+4969111286"]["fehler"], "zweite 286 im Konflikt")
check(v["+4961874191287"]["fehler"] == "Kurznummer 287 ist schon Anschluss Müller.", "Anschluss belegt 287")
check("beginnt mit 0" in v["+4961874191078"]["fehler"], "078 im Konflikt")
v2 = c.post("/api/kurznummern/vorschau", json={"muster": "1XX"}).get_json()["eintraege"]
check(next(e for e in v2 if e["e164"] == "+4961874191078")["kurz"] == "178", "Vorschau mit anderem Muster")
check(c.post("/api/kurznummern/vorschau", json={"muster": "X"}).status_code == 400, "Vorschau mit ungültigem Muster 400")

r = c.post("/api/kurznummern/anlegen", json={})
check(r.status_code == 200 and r.get_json() == {"ok": True, "gesetzt": 1}, f"nur die konfliktfreie gesetzt {r.get_json()}")
liste = {x["e164"]: x["kurz"] for x in c.get("/api/kurznummern").get_json()["liste"]}
check(liste["+4961874191286"] == "286" and not liste["+4969111286"], f"Liste {liste}")
f = Path(d + "/cfg/extensions_anlage.conf")
check("exten => 286,1,Gosub(anrufer,s,1)\n same => n,Goto(eigene,+4961874191286,1)" in f.read_text(), "im Wählplan")
r = c.post("/api/kurznummern/anlegen", json={"muster": "1XX"})
check(r.get_json()["gesetzt"] == 3, f"mit 1XX: 178, 186 und 187 {r.get_json()}")
liste = {x["e164"]: x["kurz"] for x in c.get("/api/kurznummern").get_json()["liste"]}
check(liste["+4961874191078"] == "178" and liste["+4961874191287"] == "187" and liste["+4969111286"] == "186"
      and liste["+4961874191286"] == "286", "vorhandene bleiben")
check(c.post("/api/kurznummern/anlegen", json={}).get_json()["gesetzt"] == 0, "alle haben eine: nichts mehr zu tun")

# zwischen Vorschau und Speichern belegt: kurz_setzen prüft unter der Sperre noch einmal
an = app.config["ANLAGE"]
s, j = put("rufnummer", "+4961874191299", neu=True, leitung=lid, ziel="21")
check(s == 200, "neue Rufnummer")
check(an.kurz_setzen({"+4961874191299": "286", "+4961874199999": "300"}) == 0, "belegte und unbekannte fallen weg")
check(an.kurz_setzen({"+4961874191299": "299"}) == 1 and "exten => 299,1," not in f.read_text(), "gesetzt, Wählplan schreibt erst der Aufrufer")
