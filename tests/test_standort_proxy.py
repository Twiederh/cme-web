"""Standort-Proxy: Daten je Standort in cme-web (standort_proxy.py)"""
import base64, contextlib, io, os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_ANMELDUNG="offen", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="",
                  NOTRUF_TEST="9110", IMAGE_TAG="abc123")
os.environ.pop("WG_ZENTRALE_PUB", None)
ZPUB = Path(d) / "push" / "wg" / "zentrale.pub"      # schreibt der Dienst wg der Zentrale
os.environ.pop("CME_HOST", None)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk, cme_web, standort_proxy, waehlplan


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
an = app.config["ANLAGE"]
conn = an.db.anlage()


def schluessel(n):
    return base64.b64encode(bytes([n]) * 32).decode()


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def heute(sid):
    return standort_proxy.daten(conn, sid, an.daten(klartext=True))


# --- Migration: neue Spalten, Vorgabe 0 ---
spalten = {r[1] for r in conn.execute("PRAGMA table_info(standort)")}
check({"proxy", "wg_ip", "wg_pub", "token_hash", "gekoppelt", "zuletzt"} <= spalten, "Spalten da")
check(conn.execute("PRAGMA user_version").fetchone()[0] == 7, "DB-Version 7")
check(conn.execute("SELECT proxy FROM standort WHERE id = 1").fetchone()[0] == 0, "Standort ohne Proxy")

# --- Schlüssel prüfen ---
for schlecht in ("abc", "", None, 5, "A" * 44, "A" * 42 + "B=", base64.b64encode(b"x" * 33).decode()):
    try:
        standort_proxy.einrichten(conn, 1, schlecht)
        check(False, f"Schlüssel {schlecht!r} abgelehnt")
    except ValueError:
        check(True, f"Schlüssel {str(schlecht)[:10]!r} abgelehnt")
check(conn.execute("SELECT proxy FROM standort WHERE id = 1").fetchone()[0] == 0, "nach Fehlern nichts gespeichert")

# --- Tunnel der Zentrale noch nicht bereit: zentrale.pub fehlt oder ist leer ---
for inhalt in (None, "", "\n"):
    if inhalt is not None:
        ZPUB.parent.mkdir(parents=True, exist_ok=True)
        ZPUB.write_text(inhalt)
    try:
        standort_proxy.einrichten(conn, 1, schluessel(1))
        check(False, f"zentrale.pub {inhalt!r}: abgelehnt")
    except standort_proxy.TunnelNichtBereit as e:
        check("noch nicht bereit" in str(e), f"zentrale.pub {inhalt!r}: abgelehnt")
r = c.post("/api/anlage/standort/1/proxy", json={"wg_pub": schluessel(1)})
check(r.status_code == 503 and "Tunnel der Zentrale" in r.get_json()["error"], f"POST ohne zentrale.pub: 503 {r.get_json()}")
check(conn.execute("SELECT proxy FROM standort WHERE id = 1").fetchone()[0] == 0, "ohne zentrale.pub nichts gespeichert")
ZPUB.write_text(schluessel(42) + "\n")

# --- Adressen und Token ---
s2 = put("standort", "neu", name="Lager", vorwahl="06187")["id"]
s3 = put("standort", "neu", name="Laden", vorwahl="06181")["id"]
a = standort_proxy.einrichten(conn, 1, schluessel(1))
b = standort_proxy.einrichten(conn, s2, schluessel(2))
check((a["wg_ip"], b["wg_ip"]) == ("10.99.0.2", "10.99.0.3"), f"Adressen {a['wg_ip']} {b['wg_ip']}")
check(len(a["token"]) == 64 and int(a["token"], 16) >= 0 and a["token"] != b["token"], "Token 64 hex, verschieden")
check(a["zentrale_wg_ip"] == "10.99.0.1" and a["sip_domain"] == "anlage.test" and a["zentrale_pub"] == schluessel(42),
      "Antwort vollständig, Schlüssel der Zentrale aus zentrale.pub")
alles = " ".join(str(v) for r in conn.execute("SELECT * FROM standort") for v in tuple(r))
check(a["token"] not in alles and b["token"] not in alles, "Token nirgends in der Tabelle")
check(standort_proxy.zu_token(conn, a["token"]) == 1 and standort_proxy.zu_token(conn, b["token"]) == s2, "zu_token findet")
check(standort_proxy.zu_token(conn, "falsch") is None and standort_proxy.zu_token(conn, "") is None, "falscher Token: None")
a2 = standort_proxy.einrichten(conn, 1, schluessel(3))
check(a2["wg_ip"] == "10.99.0.2" and a2["token"] != a["token"], "Neu koppeln: gleiche Adresse, neuer Token")
check(standort_proxy.zu_token(conn, a["token"]) is None and standort_proxy.zu_token(conn, a2["token"]) == 1, "alter Token tot")
standort_proxy.entkoppeln(conn, 1)
check(standort_proxy.zu_token(conn, a2["token"]) is None, "entkoppelt: Token tot")
check(conn.execute("SELECT proxy, wg_ip, wg_pub, token_hash FROM standort WHERE id = 1").fetchone()[:] == (0, None, None, None),
      "entkoppelt: Felder leer")
neu = standort_proxy.einrichten(conn, s3, schluessel(4))
check(neu["wg_ip"] == "10.99.0.2", "frei gewordene .2 wird wieder vergeben")
standort_proxy.entkoppeln(conn, s3)

# --- peers.conf und standorte ---
p = standort_proxy.peers_conf(conn, "10.99.0")
check("AllowedIPs = 10.99.0.3/32" in p and f"PublicKey = {schluessel(2)}" in p, "peers_conf: Peer des Standorts")
check("0.0.0.0" not in p and "10.99.0.2" not in p, "peers_conf: kein 0.0.0.0, entkoppelter Peer weg")
check(standort_proxy.kamailio_standorte(conn) == f"{s2} 10.99.0.3\n", "Datei standorte")

# --- daten(): Leitungen, Formate ---
PW = "Streng;Geheim-4711"
l1 = put("leitung", "neu", name="Box", art="fritzbox", standort=s2, host="192.168.178.1", benutzer="620", kennwort=PW)["id"]
l2 = put("leitung", "neu", name="Amt", art="provider", standort=1, host="sip.example.net", benutzer="konto1", kennwort="x" + PW)["id"]
put("anschluss", "21", neu=True, name="Anna", standort=s2)
put("anschluss", "22", neu=True, name="Bert", standort=s2)
put("anschluss", "30", neu=True, name="Zentrale Chef", standort=1)
put("rufnummer", "+4961874191283", neu=True, leitung=l1, ziel="21")
put("anschluss", "21", name="Anna", standort=s2, abgehend="+4961874191283")
put("standort", str(s2), name="Lager", vorwahl="06187", notruf_leitung=l1)
r = heute(s2)
check(r["notruf"] == {"host": "192.168.178.1", "port": 5060, "transport": "udp", "benutzer": "620", "kennwort": PW,
                      "ziele": {"110": "110", "112": "112", "9110": "9110"}, "standard": "061874191283"},
      f"Notruf-Zugang {r['notruf']}")
check(r["absender"]["21"] == "061874191283", f"Absender mit eigener Nummer {r['absender']}")
check(r["absender"]["22"] == "061874191283", "ohne eigene Nummer: erste Nummer der Notrufleitung (wie L_NR)")
check("30" not in r["absender"] and r["image_tag"] == "abc123" and r["sip_domain"] == "anlage.test", "nur Anschlüsse des Standorts")
put("leitung", str(l1), format="ohneplus")
check(heute(s2)["absender"]["21"] == "4961874191283", "Format ohneplus")
check(heute(s2)["notruf"]["standard"] == "4961874191283", "Absender für Geräte anderer Anschlüsse im Format der Leitung")
put("leitung", str(l1), format="e164")
check(heute(s2)["absender"]["21"] == "+4961874191283", "Format e164")
put("leitung", str(l1), format="national")
put("standort", str(s2), name="Lager", vorwahl="06187", notruf_leitung=l2)          # Leitung der Zentrale
check(heute(s2)["notruf"] is None, "Notrufleitung an anderem Standort: None")
put("standort", str(s2), name="Lager", vorwahl="06187", notruf_leitung=None)
check(heute(s2)["notruf"] is None, "ohne Notrufleitung: None")
put("leitung", str(l1), transport="tls", port=5061)
put("standort", str(s2), name="Lager", vorwahl="06187", notruf_leitung=l1)
check(heute(s2)["notruf"] is None, "TLS-Leitung: None")
put("leitung", str(l1), transport="udp", port=5060)

# --- format_nummer gegen den Kontext format der extensions.conf ---
ext = (Path(ROOT) / "asterisk/etc-anlage/extensions.conf").read_text()
block = ext.split("[format]", 1)[1].split("\n[", 1)[0]
check("exten => e164,1,Return(${ARG1})" in block and "exten => ohneplus,1,Return(${ARG1:1})" in block
      and "Return(00${ARG1:1})" in block and "Return(0${ARG1:3})" in block, "Kontext format wie erwartet")
for fmt, nr, soll in (("e164", "+4961871111", "+4961871111"), ("ohneplus", "+4961871111", "4961871111"),
                      ("national", "+4961871111", "061871111"), ("national", "+43123456", "0043123456")):
    check(waehlplan.format_nummer(fmt, nr) == soll, f"format_nummer {fmt} {nr}")

# --- Abruf ---
dat = Path(d) / "push"
protokoll = io.StringIO()
with contextlib.redirect_stdout(protokoll), contextlib.redirect_stderr(protokoll):
    k = c.post(f"/api/anlage/standort/{s2}/proxy", json={"wg_pub": schluessel(9)})
    j = k.get_json()
    check(k.status_code == 200 and j["wg_ip"] == "10.99.0.3" and len(j["token"]) == 64, f"POST einrichten {k.status_code} {j}")
    check(c.post(f"/api/anlage/standort/{s2}/proxy", json={"wg_pub": "abc"}).status_code == 400, "POST: schlechter Schlüssel 400")
    check(c.post("/api/anlage/standort/99/proxy", json={"wg_pub": schluessel(9)}).status_code == 404, "POST: Standort fehlt 404")
    check(c.get("/client/v1/standort/daten").status_code == 401, "Abruf ohne Token 401")
    check(c.get("/client/v1/standort/daten", headers={"Authorization": "Bearer falsch"}).status_code == 401, "Abruf falscher Token 401")
    check(c.get("/client/v1/standort/daten", headers={"Authorization": j["token"]}).status_code == 401, "Abruf ohne Bearer 401")
    a = c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {j['token']}"})
    liste = c.get("/api/anlage").get_data(as_text=True)
check(a.status_code == 200 and a.get_json()["notruf"]["kennwort"] == PW, "Abruf mit Token 200, Kennwort in der Antwort")
check(PW not in protokoll.getvalue() and PW not in liste, "Kennwort nicht im Protokoll und nicht in der Standortliste")
check(conn.execute("SELECT zuletzt FROM standort WHERE id = ?", (s2,)).fetchone()[0], "zuletzt gesetzt")
ort = next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == s2)
check(ort["proxy"] == 1 and ort["wg_ip"] == "10.99.0.3" and ort["zuletzt"] and "token_hash" not in ort and j["token"] not in liste,
      "Standortliste zeigt proxy, wg_ip, zuletzt, nie token_hash")

# --- Dateien ---
check((dat / "standorte").read_text() == f"{s2} 10.99.0.3\n", "Datei standorte geschrieben")
pc = dat / "wg" / "peers.conf"
check(pc.stat().st_mode & 0o777 == 0o600 and f"PublicKey = {schluessel(9)}" in pc.read_text(), "peers.conf 0600")
check(c.delete("/api/anlage/standort/99/proxy").status_code == 200, "DELETE unbekannter Standort harmlos")
check(c.delete(f"/api/anlage/standort/{s2}/proxy").status_code == 200 and (dat / "standorte").read_text() == ""
      and "[Peer]" not in pc.read_text(), "DELETE entkoppelt, Dateien leer")
check(c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {j['token']}"}).status_code == 401, "Token nach DELETE tot")
# Standort mit Proxy lässt sich nicht löschen
standort_proxy.einrichten(conn, s3, schluessel(7))
r = c.delete(f"/api/anlage/standort/{s3}")
check(r.status_code == 400 and "Standort-Proxy" in r.get_json()["error"], "Standort mit Proxy nicht löschbar")

# --- ANLAGE=cme: keine Routen ---
os.environ["ANLAGE"] = "cme"
cme = cme_web.create_app(cme_web.DemoRouter())
check(all("standort" not in str(u) for u in cme.url_map.iter_rules()), "ANLAGE=cme: keine Standort-Routen")
print("alle Prüfungen ok")
