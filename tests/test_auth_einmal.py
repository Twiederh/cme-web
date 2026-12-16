"""Anmeldung mit Einmal-Passwort und eigenem Passwort (auth.py). Start: tests/run.sh test_auth_einmal"""
import os, sys, tempfile
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.setdefault("CME_SESSION_HOURS", "1")
os.environ.setdefault("CME_SECRET_KEY", "test")
from flask import Flask
import auth
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def app_mit(cfg, web_pass="", einmal=True):
    app = Flask(__name__)
    app.testing = True
    auth.setup_auth(app, Path(ROOT), "", web_pass, einmal_dir=cfg if einmal else None)

    @app.get("/api/daten")
    def daten():
        return {"ok": True}
    return app


def login(c, pw, user="admin"):
    return c.post("/auth/local", json={"username": user, "password": pw})


# Hash
h = auth.passwort_hash("geheim-12345")
check(h.startswith("scrypt$") and len(h.split("$")) == 3 and len(bytes.fromhex(h.split("$")[1])) == 16, "Hash-Format")
check(auth.passwort_pruefen("geheim-12345", h) and not auth.passwort_pruefen("anders", h), "Hash prüft")
check(not auth.passwort_pruefen("x", "kaputt") and not auth.passwort_pruefen("x", "md5$00$00"), "kaputter Hash lehnt ab")

# Ohne Datei und ohne Hash: niemand kommt hinein
cfg = Path(tempfile.mkdtemp())
c = app_mit(cfg).test_client()
check(login(c, "").status_code == 401, "ohne Datei und Hash: leeres Passwort 401")
check(login(c, "admin").status_code == 401, "ohne Datei und Hash: 401")
check(c.get("/api/daten", headers={"Authorization": "Basic YWRtaW46"}).status_code == 401, "Basic mit leerem Passwort 401")
check(c.get("/api/daten").status_code == 401, "ohne Anmeldung 401")

# Einmal-Passwort
EP = "Abcd2345Efgh"
(cfg / auth.EINMAL_DATEI).write_text(EP + "\n")
c = app_mit(cfg).test_client()
check(login(c, "falsch").status_code == 401, "falsches Passwort 401")
check(login(c, EP, "root").status_code == 401, "falscher Benutzer 401")
r = login(c, EP)
check(r.status_code == 200 and r.get_json()["ok"], "Einmal-Passwort 200")
check(c.get("/api/auth/info").get_json()["passwort_setzen"] is True, "info.passwort_setzen true")
r = c.get("/api/daten")
check(r.status_code == 403 and r.get_json()["error"] == "Bitte zuerst ein eigenes Passwort setzen.", "API gesperrt: 403")
check(c.post("/api/auth/passwort", json={"alt": EP, "neu": "kurz12345"}).status_code == 400, "9 Zeichen: 400")
check(c.post("/api/auth/passwort", json={"alt": "falsch", "neu": "langes-passwort"}).status_code == 403, "falsches altes Passwort: 403")
check((cfg / auth.EINMAL_DATEI).exists(), "Datei noch da")
r = c.post("/api/auth/passwort", json={"alt": EP, "neu": "zehn-zeichen"})
check(r.status_code == 200, "10 Zeichen: 200")
check(not (cfg / auth.EINMAL_DATEI).exists(), "Datei gelöscht")
doc = open_db(cfg).get("anmeldung", {})
check(auth.passwort_pruefen("zehn-zeichen", doc.get("hash", "")), "Hash im Dokument anmeldung")
check(c.get("/api/auth/info").get_json()["passwort_setzen"] is False, "passwort_setzen danach false")
check(c.get("/api/daten").status_code == 200, "Sitzung nach dem Setzen frei")

c2 = app_mit(cfg).test_client()
check(login(c2, EP).status_code == 401, "Einmal-Passwort danach 401")
(cfg / auth.EINMAL_DATEI).write_text(EP)       # alte Datei taucht wieder auf: der Hash gilt
check(login(c2, EP).status_code == 401, "Datei neben Hash wird ignoriert")
r = login(c2, "zehn-zeichen")
check(r.status_code == 200 and not r.get_json()["passwort_setzen"], "neues Passwort 200")
check(c2.get("/api/daten").status_code == 200, "danach volle Rechte")
r = c2.post("/api/auth/passwort", json={"alt": "zehn-zeichen", "neu": "noch-ein-neues"})
check(r.status_code == 200 and login(app_mit(cfg).test_client(), "noch-ein-neues").status_code == 200, "Passwort ändern")

# Mit CME_WEB_PASS: wie bisher
cfg2 = Path(tempfile.mkdtemp())
app = Flask(__name__)
auth.setup_auth(app, Path(ROOT), "admin", "x", einmal_dir=cfg2)
c = app.test_client()
check(login(c, "x").status_code == 200, "CME_WEB_PASS: Login")
check(c.get("/api/auth/info").get_json().get("passwort_setzen") in (None, False), "passwort_setzen fehlt oder false")
check(c.post("/api/auth/passwort", json={"alt": "x", "neu": "langes-passwort"}).status_code == 404, "Route 404")

# Ohne einmal_dir (CME-Stack): unverändert
app = Flask(__name__)
auth.setup_auth(app, Path(ROOT), "admin", "x")
check(login(app.test_client(), "x").status_code == 200, "ohne einmal_dir: Login")

# create_app: wann der Einmal-Modus gilt
import cme_web
os.environ.pop("CME_ANMELDUNG", None)
os.environ["VM_CONFIG_DIR"] = str(cfg2)
os.environ["ANLAGE"] = "asterisk"
check(cme_web._einmal_dir("") is None, "Asterisk ohne Datei und Schalter: kein Einmal-Modus")
os.environ["CME_ANMELDUNG"] = "eigen"
check(cme_web._einmal_dir("") == cfg2, "CME_ANMELDUNG=eigen: Einmal-Modus")
check(cme_web._einmal_dir("x") is None, "mit CME_WEB_PASS: nie")
check(cme_web._einmal_dir("", demo=True) is None, "Demo: nie")
os.environ["ANLAGE"] = "cme"
check(cme_web._einmal_dir("") is None, "ANLAGE=cme: nie")
print("alles ok")
