"""Betrieb ohne CME: Anschlüsse, Gruppen, Standorte und Geräte (anlage_asterisk.py)"""
import os, sys, tempfile, threading
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import cme_web


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    """Asterisk-Attrappe: zählt das Neuladen"""
    def __init__(self):
        self.befehle, self.kaputt = [], False

    def command(self, cmd):
        if self.kaputt:
            raise ConnectionError("Asterisk startet noch")
        self.befehle.append(cmd)
        return ""


ami = Ami()
anlage_asterisk.ami_verbindung = lambda: ami
anlage_asterisk.Halten.start = lambda self: None        # keine Verbindung im Test

gefragt = []
class Router(anlage_asterisk.KeineCme):
    def show(self, *a, **k):
        gefragt.append(a)
        return super().show(*a, **k)


app = cme_web.create_app(Router())
c = app.test_client()
an = app.config["ANLAGE"]


def put(art, key, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


def ok(art, key, **w):
    s, j = put(art, key, **w)
    check(s == 200 and j["ok"], f"{art} {key} gespeichert {j.get('error', '')}")


def nein(art, key, teil, **w):
    s, j = put(art, key, **w)
    check(s == 400 and teil in j["error"], f"abgelehnt: {art} {key} {w} -> {j.get('error')}")


# --- Grundzustand ---
m = c.get("/api/meta").get_json()
check(m["anlage"] == "asterisk" and m["tabs"] == ["anlage", "softphone", "users", "phonebook"], "/api/meta")
j = c.get("/api/anlage").get_json()
check([s["name"] for s in j["standorte"]] == ["Zentrale"] and j["standorte"][0]["id"] == 1, "Standort 1 ist da")
check(j["anschluesse"] == j["gruppen"] == j["rufnummern"] == j["leitungen"] == [], "sonst leer")

# --- Anschlüsse ---
ok("anschluss", "21", neu=True, name="Thomas", standort=1)
ok("anschluss", "22", neu=True, name="Küche", standort=1)
ok("anschluss", "23", neu=True, name="Flur", standort=1)
nein("anschluss", "21", "schon", neu=True, name="Doppelt", standort=1)
for falsch in ("7", "123456", "021", "110", "112", "115", "11", "2a", "*8"):
    nein("anschluss", falsch, "Nummer", neu=True, name="x", standort=1)
nein("anschluss", "24", "Standort", neu=True, name="x", standort=9)
nein("anschluss", "24", "gibt es nicht", name="x", standort=1)
nein("anschluss", "24", "Name", neu=True, name="", standort=1)
nein("anschluss", "21", "Rufnummer", name="x", standort=1, abgehend="+4961871234")
ok("anschluss", "22", name="Küche unten", standort=1)

# --- Gruppen ---
ok("gruppe", "30", neu=True, name="Alle", mitglieder=["21", "22"], sekunden=25)
nein("gruppe", "21", "schon", neu=True, name="x", mitglieder=["22"])
nein("anschluss", "30", "schon", neu=True, name="x", standort=1)
nein("gruppe", "31", "Mitglied", neu=True, name="x", mitglieder=[])
nein("gruppe", "31", "99", neu=True, name="x", mitglieder=["99"])
nein("gruppe", "31", "doppelt", neu=True, name="x", mitglieder=["21", "21"])
nein("gruppe", "31", "Sekunden", neu=True, name="x", mitglieder=["21"], sekunden=1)
nein("gruppe", "31", "Sekunden", neu=True, name="x", mitglieder=["21"], sekunden="viel")

# --- Standorte ---
s, j = put("standort", "neu", name="Lager", vorwahl="06187")
check(s == 200 and j["id"] == 2, "zweiter Standort")
check([x["vorwahl"] for x in c.get("/api/anlage").get_json()["standorte"]] == ["", "6187"], "Vorwahl ohne führende Null")
nein("standort", "neu", "Vorwahl", name="x", vorwahl="abc")
nein("standort", "9", "gibt es nicht", name="x")
check(c.delete("/api/anlage/standort/1").status_code == 400, "Standort mit Anschlüssen bleibt")
check(c.delete("/api/anlage/standort/2").get_json()["ok"], "leerer Standort gelöscht")
check(c.delete("/api/anlage/standort/1").status_code == 400, "der letzte Standort bleibt")
check(c.put("/api/anlage/fremd/1", json={}).status_code == 404, "unbekannte Art")
check(c.get("/api/anlage").get_json()["einstellungen"] == {"hinweis_ruf": True}, "Hinweis-Anruf ab Werk an")
check(c.put("/api/anlage/einstellungen", json={"hinweis_ruf": "nein"}).status_code == 400, "nur Wahr oder Falsch")
check(c.put("/api/anlage/einstellungen", json={"hinweis_ruf": False}).get_json()["ok"]
      and c.get("/api/anlage").get_json()["einstellungen"] == {"hinweis_ruf": False}, "Hinweis-Anruf abgeschaltet")
check(c.put("/api/anlage/anschluss/21", json=[1]).status_code == 400, "kein Objekt im Aufruf")

# --- Geräte ---
G = "/api/phoneapp/mobiles"
check(c.post(G, json={"name": "LABa", "dn": "21"}).get_json()["ok"], "App angelegt")
check(c.post(G, json={"name": "LABgig", "dn": "21", "art": "telefon"}).get_json()["ok"], "Telefon angelegt")
r = c.post(G, json={"name": "LABx", "dn": "99"})
check(r.status_code == 400 and "99" in r.get_json()["error"], "unbekannter Anschluss")
check(c.post(G, json={"name": "LABx", "dn": "30"}).status_code == 400, "Geräte gehören zu Anschlüssen, nicht zu Gruppen")
check(c.post(G, json={"name": "LABx", "dn": "21", "art": "fax"}).status_code == 400, "unbekannte Art")
liste = c.get(G)
check({x["name"]: x["art"] for x in liste.get_json()["devices"]} == {"LABa": "app", "LABgig": "telefon"}, "Art in der Liste")
check("password" not in liste.get_data(as_text=True), "Liste ohne Kennwort")
check("password" not in c.get("/api/anlage").get_data(as_text=True), "Anlage ohne Kennwort")
z = c.get(G + "/LABgig/zugang").get_json()
check(z["ok"] and z["server"] == "192.168.1.110" and z["port"] == 5062 and z["domain"] == "anlage.test"
      and z["username"] == "LABgig" and z["number"] == "21" and len(z["password"]) == 12, "Zugangsdaten zum Abtippen")
check(z["password"] not in c.get(G).get_data(as_text=True), "Kennwort nicht in der Liste")
r = c.get(G + "/LABgig/zugang")
check(r.status_code == 400 and "neues" in r.get_json()["error"], "nur einmal sichtbar")
c.post(G + "/LABgig/password", json={})
z2 = c.get(G + "/LABgig/zugang").get_json()
check(z2["ok"] and z2["password"] != z["password"], "nach neuem Kennwort wieder einmal")
check(c.get(G + "/LABa/zugang").status_code == 400, "Apps bekommen einen QR-Code statt Zugangsdaten")
check(c.post(G + "/LABgig/onboarding", json={}).status_code == 400, "Telefone bekommen keinen QR-Code")
check(c.post(G + "/LABa/number", json={"dn": "22"}).get_json()["number"] == "22", "Nummer ändern")
c.post(G + "/LABa/number", json={"dn": "21"})
pw = Path(d + "/push/flexisip-passwd").read_text()
check("21@anlage.test md5:" in pw and "; LABa" in pw and "; LABgig" in pw, "Kamailio bekommt beide Geräte")
ger = {a["nummer"]: [g["name"] for g in a["geraete"]] for a in c.get("/api/anlage").get_json()["anschluesse"]}
check(ger == {"21": ["LABa", "LABgig"], "22": [], "23": []}, f"Geräte je Anschluss {ger}")

# --- Löschen ---
r = c.delete("/api/anlage/anschluss/21").get_json()
check(not r["ok"] and all(t in r["error"] for t in ("LABa", "LABgig", "30")), f"Löschen nennt die Hindernisse: {r.get('error')}")
check(c.delete("/api/anlage/anschluss/23").get_json()["ok"], "freier Anschluss gelöscht")
check(c.delete("/api/anlage/anschluss/23").status_code == 400, "zweimal löschen geht nicht")

# --- Wählplan ---
f = Path(d + "/cfg/extensions_anlage.conf")
check("exten => 21,1," in f.read_text() and "exten => 23,1," not in f.read_text(), "Wählplan geschrieben")
check(set(ami.befehle) == {"dialplan reload"}, "nur der Wählplan wird neu geladen")
n = len(ami.befehle)
ok("anschluss", "22", name="Küche", standort=1)
ok("anschluss", "22", name="Küche", standort=1)
check(len(ami.befehle) == n + 1, "gleiches Speichern lädt nicht noch einmal")
ami.kaputt = True
s, j = put("anschluss", "22", name="Keller", standort=1)
check(s == 200 and "Asterisk" in j["warnung"], f"gespeichert, obwohl Asterisk fehlt: {j['warnung']}")
check("Asterisk" in c.get("/api/anlage").get_json()["meldung"], "Meldung in der Oberfläche")
ami.kaputt = False
an.schreiben()
check(len(ami.befehle) == n + 2 and not c.get("/api/anlage").get_json()["meldung"], "Neuladen wird nachgeholt")

# --- übrige Teile ohne CME ---
check(an.numbers() == [{"number": "21", "name": "Thomas"}, {"number": "22", "name": "Keller"}], "Nummern für den Tab Benutzer")
tok = c.get("/api/phoneapp").get_json()["token"]
i = c.get("/client/v1/info?ext=21&device=LABa", headers={"Authorization": f"Bearer {tok}"}).get_json()
check(i["ok"] and i["mobile_auth"]["username"] == "LABa" and i["cme_host"] == "anlage.test" and i["cme_ip"] == "", "Info für die App")
for pfad in ("/", "/api/users", "/api/phonebook", "/api/phonebook/speeddials", "/api/phoneapp", "/api/phoneapp/devices",
             "/api/sharedline", "/api/acme", "/healthz", "/api/auth/info", "/api/user", "/static/phoneapp.js",
             "/static/anlage.js", "/static/users.js", "/static/phonebook.js", "/static/acme.js"):
    check(c.get(pfad).status_code == 200, f"{pfad} geht")
seite = c.get("/").get_data(as_text=True)
check("anschluss-card" in seite and "CME Telefonanlage" not in seite and "f-phone" not in seite, "eigene Startseite ohne CME-Teile")
check([x["tag"] for x in c.get("/api/phoneapp/devices").get_json()["numbers"]] == ["21", "22"], "Anschlüsse im Formular")
check(c.post("/api/phonebook/entries", json={"number": "061871234", "name": "Max"}).get_json()["ok"], "Telefonbuch")
check(c.post("/api/phonebook/collect", json={}).get_json()["ok"], "keine Anrufliste der CME")
check(c.get("/api/status").status_code == 404 and c.get("/api/voicemail").status_code == 404, "CME-Teile sind nicht da")
check(gefragt == [], f"der Router wird nie gefragt: {gefragt}")
try:
    anlage_asterisk.KeineCme().configure(["x"])
    check(False, "Router ohne CME")
except Exception as e:
    check("CME" in str(e), "ohne CME gibt es keinen Router")

# Kamailio meldet eine Anmeldung: Anzeige im Tab Softphone
import socket, time
so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
so.settimeout(0.5)
for _ in range(20):
    so.sendto(("NOTIFY sip:cme-web@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP x;branch=z9hG4bK1\r\nFrom: <sip:k@x>;tag=1\r\n"
               "To: <sip:c@x>\r\nCall-ID: 1\r\nCSeq: 1 NOTIFY\r\nEvent: x-cme-app\r\nX-CME-Device: LABa\r\n"
               "X-CME-Number: 21\r\nX-CME-Expires: 600\r\nContent-Length: 0\r\n\r\n").encode(), ("127.0.0.1", 5074))
    try:
        so.recv(2000)
        break
    except OSError:
        time.sleep(0.2)
sl = c.get("/api/sharedline").get_json()
check([(a["name"], a["state"]) for a in sl["apps"]] == [("LABa", "angemeldet")] and not sl["error"], f"Anmeldung sichtbar {sl['error']}")

# gleichzeitiges Anlegen derselben Nummer: genau einer gewinnt
erg = []
ts = [threading.Thread(target=lambda: erg.append(put("anschluss", "40", neu=True, name="x", standort=1)[0])) for _ in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
check(sorted(erg) == [200] + [400] * 5, f"gleichzeitig angelegt: {erg}")
print("ok")

# gehaltene Gespräche: Meldung der App und Ereignis aus Asterisk treffen sich in halten.py
class Ereignisse:
    def getvar(self, ch, name):
        return {"ANLAGE_NR": "21", "BRIDGEPEER": "x", "CHANNEL(pjsip,call-id)": "c1", "CHANNEL(pjsip,local_tag)": "ast",
                "CHANNEL(pjsip,remote_tag)": "dev"}.get(name, "")

    def action(self, *a, **f): pass
    def dbput(self, *a): pass
    dbdel = dbdeltree = dbput


ami.kaputt = False
check(an.halten is not None, "Halten ist eingerichtet")
an.halten.ami, an.halten.warten = Ereignisse(), 0
H = {"Authorization": "Bearer " + c.get("/api/phoneapp").get_json()["token"]}
last = c.get("/client/v1/events?ext=21&since=0", headers=H).get_json()["last"]
r = c.post("/client/v1/held", headers=H, json={"device": "LABgig", "held": "1", "callId": "c1", "localTag": "x",
                                               "remoteTag": "y", "remoteURI": "sip:22@z"}).get_json()
check(r["ok"] and r["sent"] == 0, "Meldung der App löst allein nichts aus")
an.halten.handle({"Event": "Hold", "Channel": "PJSIP/kamailio-1", "ConnectedLineNum": "22", "ConnectedLineName": "Keller"})
an.halten.faellig()
e = c.get(f"/client/v1/events?ext=21&since={last}&wait=0", headers=H).get_json()["events"]
check(len(e) == 1 and {k: v for k, v in e[0].items() if k not in ("id", "time")} == {
    "type": "held", "callId": "c1", "localTag": "ast", "remoteTag": "dev", "remoteURI": "sip:22@anlage.test",
    "remoteName": "Keller", "holder": "LABgig"}, f"Ereignis für die anderen Geräte {e}")
os._exit(0)
