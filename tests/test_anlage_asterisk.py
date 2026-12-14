"""Betrieb ohne CME: Anschlüsse, Gruppen, Standorte und Geräte (anlage_asterisk.py)"""
import contextlib, io, os, sys, tempfile, threading, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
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
        self.befehle, self.kaputt, self.ausgabe = [], False, {}

    def command(self, cmd):
        if self.kaputt:
            raise ConnectionError("Asterisk startet noch")
        if " show " in cmd:
            return self.ausgabe.get(cmd, "")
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


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


def ok(art, key, /, **w):
    s, j = put(art, key, **w)
    check(s == 200 and j["ok"], f"{art} {key} gespeichert {j.get('error', '')}")


def nein(art, key, teil, /, **w):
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

# --- Postfächer ---
def nachricht(box, ordner, n):
    o = Path(d + f"/spool/default/{box}/{ordner}")
    o.mkdir(parents=True, exist_ok=True)
    (o / f"msg{n:04d}.txt").write_text(f"[message]\ncallerid=<22>\norigtime=1\nmsg_id={box}{ordner}{n}\nduration=2\n")


def fach(nr):
    return next((p for p in c.get("/api/anlage").get_json()["postfaecher"] if p["nummer"] == nr), None)


AN = {"eingeschaltet": True}
nein("postfach", "21", "PIN", **AN)
for pin in ("123", "12345678901", "12a4", "١٢٣٤", 1234):
    nein("postfach", "21", "PIN", **AN, pin=pin)
for sek in (4, 121, "viel", True):
    nein("postfach", "21", "Klingelzeit", **AN, pin="0471", sekunden=sek)
for adr in ("a,b@example.org", "a@example.org\nx", "keine", "a|b@example.org"):
    nein("postfach", "21", "E-Mail", **AN, pin="0471", email=adr)
nein("postfach", "99", "gibt es nicht", **AN, pin="0471")
nein("postfach", "21", "ja oder nein", eingeschaltet="x", pin="0471")
check(c.get("/api/anlage").get_json()["postfaecher"] == [], "nichts davon gespeichert")
vorher = len(ami.befehle)
ok("postfach", "21", **AN, pin="0471", sekunden=15, email="a@example.org")
check(sorted(ami.befehle[vorher:]) == ["dialplan reload", "module reload app_voicemail.so"], f"nur Neuladen {ami.befehle[vorher:]}")
ok("postfach", "21", **AN, sekunden=15, email="a@example.org")
check(len(ami.befehle) == vorher + 2, "zweimal dasselbe lädt nichts neu")
mb = Path(d + "/cfg/mailboxes.conf")
check("21 => 0471,Thomas,a@example.org,," in mb.read_text() and mb.stat().st_mode & 0o777 == 0o640, "Datei für Asterisk, PIN behalten")
check(fach("21") == {"nummer": "21", "eingeschaltet": True, "sekunden": 15, "email": "a@example.org", "neu": 0, "alt": 0}, f"{fach('21')}")
check("0471" not in c.get("/api/anlage").get_data(as_text=True) and '"pin"' not in c.get("/api/anlage").get_data(as_text=True), "PIN nie in der Antwort")
check(c.get("/api/anlage").get_json()["mail"] is False, "kein Mailserver")

# am Telefon geänderte PIN: gilt weiter, bis hier eine neue gesetzt wird
geheim = Path(d + "/spool/default/21/secret.conf")
geheim.parent.mkdir(parents=True, exist_ok=True)
geheim.write_text("[general]\npassword=9999\n")
ok("postfach", "21", **AN, sekunden=20)
check(geheim.exists() and fach("21")["email"] == "a@example.org", "Änderung ohne PIN und E-Mail behält beides")
vorher = len(ami.befehle)
ok("postfach", "21", **AN, pin="0471")
check(not geheim.exists() and "module reload app_voicemail.so" in ami.befehle[vorher:], "neue PIN gilt, auch wenn sie hier schon stand")

for n in range(2):
    nachricht("21", "INBOX", n)
nachricht("21", "Old", 0)
nachricht("22", "INBOX", 0)
check((fach("21")["neu"], fach("21")["alt"]) == (2, 1), "Zahl der Nachrichten")
ok("postfach", "21", eingeschaltet=False)
check("21 =>" not in mb.read_text() and (fach("21")["eingeschaltet"], fach("21")["neu"]) == (False, 2), "abgeschaltet: Nachrichten bleiben")
ok("postfach", "21", **AN)
check("21 => 0471," in mb.read_text(), "wieder an: PIN von vorher")
ok("postfach", "30", **AN, pin="5555")
check("30 => 5555,Alle," in mb.read_text(), "Postfach einer Gruppe")
ok("anschluss", "23", name="Flur, neu", standort=1)
ok("postfach", "23", eingeschaltet=False)
check(fach("23") is None, "nie eingeschaltet: nichts gespeichert")

ok("postfach", "23", **AN, pin="1234")
for n in range(2):
    nachricht("23", "INBOX", n)
r = c.delete("/api/anlage/anschluss/23")
check(r.status_code == 400 and "2 Nachrichten" in r.get_json()["error"] and fach("23")["neu"] == 2, "Löschen nennt die Nachrichten")
check(c.delete("/api/anlage/anschluss/23?nachrichten=1").get_json()["ok"] and fach("23") is None
      and not Path(d + "/spool/default/23").exists() and Path(d + "/spool/default/22").exists(), "gelöscht samt Nachrichten")
ok("anschluss", "23", neu=True, name="Flur", standort=1)
check(c.delete("/api/anlage/postfach/21").status_code == 404, "Postfächer werden abgeschaltet, nicht gelöscht")

# --- Löschen ---
r = c.delete("/api/anlage/anschluss/21").get_json()
check(not r["ok"] and all(t in r["error"] for t in ("LABa", "LABgig", "30")), f"Löschen nennt die Hindernisse: {r.get('error')}")
check(c.delete("/api/anlage/anschluss/23").get_json()["ok"], "freier Anschluss gelöscht")
check(c.delete("/api/anlage/anschluss/23").status_code == 400, "zweimal löschen geht nicht")

# --- Wählplan ---
f = Path(d + "/cfg/extensions_anlage.conf")
check("exten => 21,1," in f.read_text() and "exten => 23,1," not in f.read_text(), "Wählplan geschrieben")
check(ami.befehle.count("module reload res_pjsip.so") == 1 and set(ami.befehle) == {"dialplan reload", "module reload res_pjsip.so", "module reload app_voicemail.so"},
      "Leitungen nur beim Start geladen, danach nur der Wählplan")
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

# --- Leitungen ---
PW = "Streng;Geheim-4711"
pj = Path(d + "/cfg/pjsip_anlage.conf")
def leitungen():
    return {x["id"]: x for x in c.get("/api/anlage").get_json()["leitungen"]}
protokoll = io.StringIO()
with contextlib.redirect_stdout(protokoll), contextlib.redirect_stderr(protokoll):
    s, j = put("leitung", "neu", name="Amt", art="provider", standort=1, host="sip.example.net", benutzer="konto1", kennwort=PW)
    antwort = c.get("/api/anlage").get_data(as_text=True)
check(s == 200 and j["id"] == 1, f"Leitung angelegt {j}")
l = leitungen()[1]
check({k: l[k] for k in ("port", "transport", "anmelden", "format", "gerufen", "absender", "ausland", "minuten", "gleichzeitig")}
      == {"port": 5060, "transport": "udp", "anmelden": 1, "format": "e164", "gerufen": "to", "absender": "pai", "ausland": 0,
          "minuten": 120, "gleichzeitig": 2}, "Vorgaben für Provider")
check(l["kennwort_gesetzt"] and l["kennwort_lesbar"] and "kennwort" not in l, "Kennwort nur als Zustand")
check(ami.befehle[-1] == "module reload res_pjsip.so", "Leitungen neu geladen")
s, j = put("leitung", "neu", name="Box", art="fritzbox", standort=1, host="192.168.1.1", benutzer="620", kennwort=PW + "2")
l = leitungen()[2]
check((l["format"], l["gerufen"], l["absender"]) == ("national", "fest", "konto"), "Vorgaben für Fritz!Box")
s, j = put("leitung", "neu", name="TK", art="trunk", standort=1, host="10.0.0.5")
check(s == 200 and leitungen()[3]["anmelden"] == 0 and not leitungen()[3]["kennwort_gesetzt"], "TK-Anlage ohne Anmeldung")
def klartext():
    for f in Path(d).rglob("*"):
        if f.is_file() and f != pj and "Geheim-4711".encode() in f.read_bytes():
            yield f.name
check(list(klartext()) == [] and "Geheim-4711" not in antwort + protokoll.getvalue(), "Klartext nirgends außer in der Datei für Asterisk")
check("password = Streng\\;Geheim-4711\n" in pj.read_text() and pj.stat().st_mode & 0o777 == 0o640, "Datei für Asterisk, 0640")
ok("leitung", "1", name="Amt 2", minuten=60)
l = leitungen()[1]
check(l["name"] == "Amt 2" and l["minuten"] == 60 and l["host"] == "sip.example.net" and "Geheim-4711\n" in pj.read_text(),
      "Speichern ohne Kennwort und andere Felder behält sie")
ok("leitung", "1", kennwort="")
check(leitungen()[1]["kennwort_gesetzt"], "leeres Feld ändert das Kennwort nicht")
basis = dict(name="x", art="sip", standort=1, host="h.example", benutzer="u", kennwort="p")
for feld, wert, teil in (("host", "", "Server"), ("host", "a b", "Server"), ("host", "192.168.1.110", "Server"), ("port", 0, "Port"), ("port", "x", "Port"),
                         ("transport", "ws", "Transport"), ("art", "isdn", "Art"), ("standort", 9, "Standort"), ("format", "x", "Format"),
                         ("gerufen", "x", "Rufnummer"), ("absender", "x", "Absender"), ("minuten", 0, "Minuten"), ("gleichzeitig", 0, "Gespräche"),
                         ("benutzer", "", "Benutzer"), ("kennwort", "", "Kennwort"), ("ausland", "ja", "Ausland"), ("anmelden", "ja", "Anmelden"),
                         ("name", "", "Name")):
    nein("leitung", "neu", teil, **{**basis, feld: wert})
for feld in ("host", "benutzer", "kennwort", "transport", "format", "port"):
    check(put("leitung", "neu", **{**basis, feld: "a\nb=c"})[0] == 400, f"Zeilenumbruch in {feld}")
s, j = put("leitung", "neu", **{**basis, "kennwort": "Sehr\nGeheim"})
check("Geheim" not in j["error"], "Fehlermeldung nennt das Kennwort nicht")
nein("leitung", "9", "gibt es nicht", name="x")

# --- Rufnummern ---
ok("rufnummer", "+4961871111", neu=True, leitung=1, ziel="21")
ok("rufnummer", "+4961872222", neu=True, leitung=2, ziel="30")
nein("rufnummer", "+4961871111", "schon", neu=True, leitung=1, ziel="21")
nein("rufnummer", "061871111", "+49", neu=True, leitung=1, ziel="21")
nein("rufnummer", "+4961873333", "Leitung", neu=True, leitung=9, ziel="21")
nein("rufnummer", "+4961873333", "99", neu=True, leitung=1, ziel="99")
nein("rufnummer", "+4961873333", "gibt es nicht", leitung=1, ziel="21")
nein("rufnummer", "+4961873333", "eine Rufnummer", neu=True, leitung=2, ziel="21")
ok("rufnummer", "+4961873333", neu=True, leitung=1, ziel="22")
nein("leitung", "1", "höchstens eine Rufnummer", gerufen="fest")
ok("rufnummer", "+4961871111", leitung=1, ziel="30")
ok("anschluss", "21", name="Thomas", standort=1, abgehend="+4961871111")
for pfad, teil in (("rufnummer/+4961871111", "21"), ("leitung/1", "+4961871111"), ("gruppe/30", "+4961871111")):
    r = c.delete("/api/anlage/" + pfad)
    check(r.status_code == 400 and teil in r.get_json()["error"], f"{pfad} wird noch benutzt: {r.get_json()['error']}")
ok("standort", "1", name="Zentrale", vorwahl="6187", notruf_leitung=3)
check(put("standort", "1", name="Zentrale", notruf_leitung=9)[0] == 400, "Notrufleitung muss es geben")
ok("standort", "1", name="Zentrale", vorwahl="6187")
check(c.get("/api/anlage").get_json()["standorte"][0]["notruf_leitung"] == 3, "Notrufleitung bleibt ohne Angabe")
check("Zentrale" in c.delete("/api/anlage/leitung/3").get_json()["error"], "Notrufleitung wird noch benutzt")
ok("standort", "1", name="Zentrale", vorwahl="6187", notruf_leitung=None)

# --- Zustand ---
# Ausgabe von Asterisk 20 (14.12.); „Rejected“ steht dort auch, wenn niemand antwortet
def asterisk(an1, an2, tk):
    ami.ausgabe = {"pjsip show registrations": f"""
 <Registration/ServerURI..............................>  <Auth....................>  <Status.......>
==========================================================================================

 leitung-1/sip:sip.example.net:5060                      leitung-1                   {an1}
 leitung-2/sip:192.168.1.1:5060                          leitung-2                   {an2}

Objects found: 2
""", "pjsip show contacts": f"""
  Contact:  kamailio/sip:172.30.78.20:5064                 31a8900a00 NonQual         nan
  Contact:  leitung-1/sip:sip.example.net:5060             57a69b0910 NonQual         nan
  Contact:  leitung-3/sip:10.0.0.5:5060                    57a69b0910 {tk}
"""}
    return {i: x["zustand"] for i, x in leitungen().items()}
check(asterisk("Registered        (exp. 77s)", "Rejected          (exp. 264s)", "Avail         0.874")
      == {1: "angemeldet", 2: "abgelehnt", 3: "ohne Anmeldung"}, "Zustand aus Asterisk")
ami.ausgabe["database show minuten"] = f"/minuten/1/{time.strftime('%Y%m%d')}                : 95\n/minuten/1/20200101      : 7\n2 results found.\n"
check({i: x["verbraucht"] for i, x in leitungen().items()} == {1: 95, 2: 0, 3: 0}, "verbrauchte Sekunden von heute")
gemeldet = []
class Melder:
    def action(self, name, Command): return {"Output": ami.ausgabe.get(Command, "")}
    def dbput(self, *x): gemeldet.append(x)
    def dbdel(self, *x): gemeldet.append(x)
alt, an.halten.ami = an.halten.ami, Melder()
an.stand_melden()
an.halten.ami = alt
check(gemeldet == [("leitung-weg", "1", "0"), ("leitung-weg", "2", "1"), ("leitung-weg", "3", "0")], f"Notruf meidet tote Leitungen {gemeldet}")
check(asterisk("Unregistered      (exp. 30s ago)", "Rejected          (exp. 30s)", "Unavail         nan")
      == {1: "nicht erreichbar", 2: "nicht erreichbar", 3: "nicht erreichbar"}, "nicht erreichbar")
check(asterisk("Unregistered", "Stopped", "NonQual         nan")
      == {1: "meldet sich an", 2: "abgelehnt", 3: ""}, "noch nicht versucht")
check(asterisk("Unregistered      (exp. 9s)", "Unregistered      (exp. 3s ago)", "Unknown         nan")
      == {1: "meldet sich an", 2: "meldet sich an", 3: ""}, "kurz nach dem Start von Asterisk")
gemeldet.clear()
an.halten.ami = Melder()
an.stand_melden()
an.halten.ami = alt
check(gemeldet == [], f"noch nicht versucht heißt nicht tot {gemeldet}")
ami.kaputt = True
check({x["zustand"] for x in leitungen().values()} == {""}, "ohne Asterisk unbekannt")
ami.kaputt = False

# --- Hinweise ---
import waehlplan
def hinweise(zustand="angemeldet", verbraucht=0, ort=None, leitung=None, anschluss=None, leer=False):
    """Eine vollständig eingerichtete Anlage, davon abweichend nur das Angegebene"""
    l = {"id": 1, "name": "Amt", "standort": 1, "transport": "tls", "ausland": 0, "minuten": 120, "gerufen": "to",
         "kennwort_gesetzt": True, "kennwort_lesbar": True, **(leitung or {})}
    d_ = waehlplan.Daten([{"id": 1, "name": "Zentrale", "vorwahl": "6187", "notruf_leitung": 1, **(ort or {})}],
                         [{"nummer": "21", "name": "Thomas", "standort": 1, "abgehend": "+4961871111", **(anschluss or {})}], [],
                         [] if leer else [{"e164": "+4961871111", "leitung": 1, "ziel": "21"}], [] if leer else [l])
    return [(h["stufe"], h["text"]) for h in anlage_asterisk.hinweise(d_, {1: zustand}, {1: verbraucht})]
def meldet(liste, stufe, teil):
    check(any(s == stufe and teil in t for s, t in liste), f"{stufe}: {teil} {liste}")
check(hinweise() == [], "alles in Ordnung: keine Hinweise")
check(hinweise("ohne Anmeldung") == [], "Leitung ohne Anmeldung ist in Ordnung")
check(hinweise("meldet sich an") == [], "Anmeldung läuft noch")
meldet(hinweise(ort={"notruf_leitung": None}), "bad", "keine Notrufleitung")
for z in ("abgelehnt", "nicht erreichbar"):
    meldet(hinweise(z), "bad", "Zentrale: Die Notrufleitung")
    meldet(hinweise(z), "bad", f"Amt: {z}")
meldet(hinweise(""), "warn", "unbekannt")
h = hinweise(leer=True, ort={"notruf_leitung": None}, anschluss={"abgehend": None})
check(len(h) == 1 and h[0][0] == "bad" and "110 und 112" in h[0][1], f"ohne Leitung genau ein Hinweis {h}")
meldet(hinweise(leitung={"transport": "udp"}), "info", "unverschlüsselt")
meldet(hinweise("", leitung={"kennwort_lesbar": False}), "bad", "Kennwort neu eingeben")
check(not any("unbekannt" in t for _, t in hinweise("", leitung={"kennwort_lesbar": False})), "Ursache statt „unbekannt“")
meldet(hinweise(leitung={"ausland": 1}), "info", "Ausland")
meldet(hinweise(verbraucht=7200), "warn", "Minuten")
check(hinweise(verbraucht=7199) == [], "Minuten noch nicht verbraucht")
meldet(hinweise(anschluss={"abgehend": None}), "info", "21 Thomas")
stufen = [s for s, _ in hinweise("abgelehnt", leitung={"transport": "udp"}, verbraucht=7200)]
check(stufen == sorted(stufen, key=["bad", "warn", "info"].index), f"Wichtiges zuerst {stufen}")
d_ = waehlplan.Daten([{"id": 1, "name": "Z", "vorwahl": "", "notruf_leitung": 1}], [], [], [],
                     [{"id": 1, "name": "Box", "transport": "tls", "ausland": 0, "minuten": 1, "gerufen": "fest", "kennwort_lesbar": True}])
meldet([(h["stufe"], h["text"]) for h in anlage_asterisk.hinweise(d_, {1: "angemeldet"}, {})], "warn", "noch keine Rufnummer")
j = c.get("/api/anlage").get_json()
check(j["hinweise"] and all(set(h) == {"stufe", "text"} for h in j["hinweise"]), "API liefert Hinweise")
check(j["vorgaben"]["fritzbox"]["format"] == "national", "API liefert die Vorgaben je Art")
s, j = put("standort", "neu", name="Notrufprobe", vorwahl="", notruf_leitung=3)
check(s == 200 and [x["notruf_leitung"] for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == j["id"]] == [3],
      "neuer Standort gleich mit Notrufleitung")
nein("standort", "neu", "gibt es nicht", name="x", vorwahl="", notruf_leitung=99)
check(c.delete(f"/api/anlage/standort/{j['id']}").get_json()["ok"], "wieder weg")

# Asterisk benutzt ein geändertes Kennwort sonst erst beim nächsten Auffrischen, so lange stünde dort „angemeldet“
ami.befehle.clear()
ok("leitung", "1", kennwort="neu")
check(ami.befehle[-1] == "pjsip send register leitung-1" and len(ami.befehle) == 2, f"erst neu laden, dann neu anmelden {ami.befehle}")
ami.befehle.clear()
ok("leitung", "1", name="Festnetz", minuten=61, gleichzeitig=3, ausland=1, host=leitungen()[1]["host"], kennwort="")
check(not any("register" in b for b in ami.befehle), f"sonst bleibt sie angemeldet, sie ist dabei kurz nicht erreichbar {ami.befehle}")
ok("leitung", "1", port=5070)
check(ami.befehle[-1] == "pjsip send register leitung-1", "anderer Port")
ami.befehle.clear()
ok("leitung", "3", minuten=60)
check(not any("register" in b for b in ami.befehle), "Leitung ohne Anmeldung")

# --- Schlüsseldatei weg (Umzug) und Neustart ---
Path(d + "/cfg/anlage.key").unlink()
an2 = anlage_asterisk.AsteriskAnlage(Path(d + "/cfg"))
an2.schreiben()
l = leitungen()
check([l[i]["kennwort_lesbar"] for i in (1, 2, 3)] == [False, False, True] and l[1]["kennwort_gesetzt"], "Kennwort neu eingeben")
t = pj.read_text()
check("leitung-1]" not in t and "leitung-2]" not in t and "[leitung-3]" in t, "nur die unlesbaren Leitungen fehlen")
ok("leitung", "1", kennwort=PW)
check(leitungen()[1]["kennwort_lesbar"] and "[leitung-1]" in pj.read_text(), "neu eingegeben, Leitung wieder da")

# --- wegräumen ---
ok("anschluss", "21", name="Thomas", standort=1)
for x in ("rufnummer/+4961871111", "rufnummer/+4961872222", "rufnummer/+4961873333", "leitung/1", "leitung/2", "leitung/3"):
    check(c.delete("/api/anlage/" + x).get_json()["ok"], f"{x} gelöscht")
check("leitung-" not in pj.read_text(), "keine Leitung mehr in der Datei")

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
for _ in range(20):                                 # die Bestätigung geht hinaus, bevor die Anmeldung eingetragen ist
    sl = c.get("/api/sharedline").get_json()
    if sl["apps"]:
        break
    time.sleep(0.1)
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
