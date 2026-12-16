"""Zweiter Faktor (totp.py), Herkunft der Anfrage und „Verwaltung von außen“ (auth.py, zugriff.py).
Start: tests/run.sh test_auth_totp"""
import os, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.setdefault("CME_SESSION_HOURS", "1")
os.environ.setdefault("CME_SECRET_KEY", "test")
os.environ.pop("VERWALTUNG_NETZE", None)
TRAEFIK = "172.31.0.14"
os.environ["TRAEFIK_IP"] = TRAEFIK
from flask import Flask, request
import auth, totp, zugriff
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# ---------- totp.py ----------
RFC = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"      # Base32 von 12345678901234567890
for t, soll in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
                (1234567890, "005924"), (2000000000, "279037")):
    check(totp.code(RFC, t) == soll, f"RFC 6238 Zeit {t}: {soll}")
g = totp.neues_geheimnis()
check(len(g) == 32 and "=" not in g and len(totp._schluessel(g)) == 20, "neues Geheimnis: 20 Byte, Base32 ohne =")
T = 1700000000
s = T // 30
check(totp.pruefen(RFC, totp.code(RFC, T), T, None) == s, "Code im eigenen Zeitschritt")
check(totp.pruefen(RFC, totp.code(RFC, T - 30), T, None) == s - 1, "Fenster -1")
check(totp.pruefen(RFC, totp.code(RFC, T + 30), T, None) == s + 1, "Fenster +1")
check(totp.pruefen(RFC, totp.code(RFC, T - 60), T, None) is None, "Fenster -2 abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T + 60), T, None) is None, "Fenster +2 abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T), T, s) is None, "gleicher Zeitschritt zweimal abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T - 30), T, s) is None, "älterer Zeitschritt nach Benutzung abgelehnt")
check(totp.pruefen("", "123456", T, None) is None, "leeres Geheimnis abgelehnt")
check(totp.pruefen("!!kein-base32", "123456", T, None) is None, "Unsinn als Geheimnis abgelehnt")
check(totp.pruefen(RFC, "", T, None) is None and totp.pruefen(RFC, "12345", T, None) is None
      and totp.pruefen(RFC, "١٢٣٤٥٦", T, None) is None, "leerer, kurzer, nicht-ASCII-Code abgelehnt")

# ---------- öffentliche Adresse ----------
check(not zugriff.oeffentlich("192.168.1.5") and not zugriff.oeffentlich("10.1.2.3")
      and not zugriff.oeffentlich("127.0.0.1") and not zugriff.oeffentlich("fd00::1")
      and not zugriff.oeffentlich("::ffff:192.168.1.5"), "private Adressen")
check(zugriff.oeffentlich("203.0.113.5") and zugriff.oeffentlich("2001:db8::1") and zugriff.oeffentlich("")
      and zugriff.oeffentlich("kaputt"), "öffentliche und unlesbare Adressen")
os.environ["VERWALTUNG_NETZE"] = "192.168.7.0/24"
check(zugriff.oeffentlich("192.168.1.5") and not zugriff.oeffentlich("192.168.7.9"), "VERWALTUNG_NETZE gilt")
os.environ["VERWALTUNG_NETZE"] = "192.168.7.0/24,unsinn"
check(zugriff.oeffentlich("192.168.7.9"), "ungültige Netzliste: alles öffentlich")
os.environ.pop("VERWALTUNG_NETZE")

# ---------- Anwendung ----------
LAN, AUSSEN = "192.168.1.5", "203.0.113.5"
PW = "eigenes-passwort"


def app_mit(cfg, web_pass="", einmal=True):
    app = Flask(__name__)
    app.testing = True
    auth.setup_auth(app, Path(ROOT), "admin" if web_pass else "", web_pass, einmal_dir=cfg if einmal else None)

    @app.get("/api/daten")
    def daten():
        return {"ok": True}

    @app.get("/hooks/ip")      # offener Pfad: zeigt, welche Adresse cme-web sieht
    def ip():
        return {"ip": auth.client_ip(request), "schema": request.scheme}
    return app


def client(app, ip):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    return c


def login(c, pw=PW, code=None):
    d = {"username": "admin", "password": pw}
    if code is not None:
        d["code"] = code
    return c.post("/auth/local", json=d)


cfg = Path(tempfile.mkdtemp())
db = open_db(cfg)
db.put("anmeldung", {"hash": auth.passwort_hash(PW)})
app = app_mit(cfg)

# Herkunft
r = client(app, TRAEFIK).get("/hooks/ip", headers={"X-Forwarded-For": AUSSEN, "X-Forwarded-Proto": "https"})
check(r.get_json() == {"ip": AUSSEN, "schema": "https"}, "X-Forwarded-* von Traefik übernommen")
r = client(app, AUSSEN).get("/hooks/ip", headers={"X-Forwarded-For": LAN, "X-Forwarded-Proto": "https"})
check(r.get_json() == {"ip": AUSSEN, "schema": "http"}, "X-Forwarded-* von anderer Adresse ignoriert")
r = client(app, LAN).get("/hooks/ip", headers={"X-Forwarded-For": "8.8.8.8"})
check(r.get_json()["ip"] == LAN, "auch aus dem LAN kein XFF ohne Traefik")
os.environ["TRAEFIK_IP"] = ""
a2 = app_mit(cfg)
os.environ["TRAEFIK_IP"] = TRAEFIK
r = client(a2, TRAEFIK).get("/hooks/ip", headers={"X-Forwarded-For": AUSSEN})
check(r.get_json()["ip"] == TRAEFIK, "ohne TRAEFIK_IP nie XFF")

# extern aus (Standard)
c = client(app, AUSSEN)
t0 = time.time()
r = login(c)
check(r.status_code == 403 and r.get_json()["error"] == "Anmeldung von außen ist ausgeschaltet."
      and "totp" not in r.get_json() and time.time() - t0 >= 0.9, "außen bei extern aus: 403 (auch mit richtigem Passwort)")
check(login(c, "falsch").status_code == 403, "außen bei extern aus, falsches Passwort: ebenfalls 403")
check(c.get("/api/daten").status_code == 403, "außen bei extern aus: API 403")
check(c.get("/").status_code == 403, "außen bei extern aus: Seiten 403")
check(c.get("/hooks/ip").status_code == 200 and c.get("/client/v1/x").status_code == 404, "offene Pfade unberührt")
cx = client(app, TRAEFIK)
r = cx.post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": AUSSEN})
check(r.status_code == 403, "über Traefik von außen: 403")
r = cx.post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": LAN})
check(r.status_code == 200, "über Traefik aus dem LAN: 200")
r = client(app, AUSSEN).post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": LAN})
check(r.status_code == 403, "gefälschtes XFF von außen: 403")

# LAN: kein Code nötig
lan = client(app, LAN)
r = login(lan)
check(r.status_code == 200 and r.get_json()["ok"], "aus dem LAN ohne Code: 200")
check(lan.get("/api/daten").status_code == 200, "LAN-Sitzung frei")

# zugriff-API
z = lan.get("/api/zugriff").get_json()
check(z["ok"] and z["extern"] is False and z["totp"] is False and "192.168.0.0/16" in z["verwaltung_netze"],
      "GET /api/zugriff")
r = lan.put("/api/zugriff", json={"extern": True})
check(r.status_code == 400 and r.get_json()["error"] == "Erst den zweiten Faktor einrichten.", "extern ohne TOTP: 400")
check(lan.put("/api/zugriff", json={"extern": "ja"}).status_code == 400, "extern kein bool: 400")
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": "123456"}).status_code == 400, "bestätigen ohne Start: 400")
r = lan.post("/api/zugriff/totp/start", json={})
j = r.get_json()
geheim = j["geheimnis"]
check(r.status_code == 200 and j["otpauth"] == f"otpauth://totp/CME-Anlage:admin?secret={geheim}&issuer=CME-Anlage",
      "Start: otpauth-URL")
try:
    import segno  # noqa: F401
    check(j["qr"].startswith("<svg"), "Start: QR als SVG")
except ImportError:
    print("Hinweis: segno fehlt, QR nicht geprüft")
check(not db.get("anmeldung", {}).get("totp"), "vor dem Bestätigen nichts gespeichert")
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": "000000" if totp.code(geheim, time.time()) != "000000" else "111111"}).status_code == 400,
      "falscher Code: 400")
r = lan.post("/api/zugriff/totp/bestaetigen", json={"code": totp.code(geheim, time.time())})
check(r.status_code == 200, "richtiger Code: gespeichert")
doc = db.get("anmeldung", {})
check(doc.get("totp") == geheim and isinstance(doc.get("totp_letzter"), int) and doc.get("hash"), "Dokument anmeldung")
check(lan.get("/api/zugriff").get_json()["totp"] is True, "totp: true")
r = lan.put("/api/zugriff", json={"extern": True})
check(r.status_code == 200 and db.get("zugriff", {}) == {"extern": True}, "extern einschalten")

# extern an: außen mit Code
c = client(app, AUSSEN)
r = login(c, "falsch")
check(r.status_code == 401 and "totp" not in r.get_json(), "außen, falsches Passwort: 401 ohne totp")
r = login(c)
check(r.status_code == 401 and r.get_json() == {"ok": False, "totp": True,
      "error": "Bitte den Code aus der Authenticator-App eingeben."}, "außen ohne Code: 401 totp")
check(c.get("/api/daten").status_code == 401, "ohne Code keine Sitzung")
r = login(c, code="000000" if totp.code(geheim, time.time() + 30) != "000000" else "111111")
check(r.status_code == 401 and r.get_json()["totp"] is True, "außen falscher Code: 401 totp")
r = login(c, "falsch", code=totp.code(geheim, time.time() + 30))
check(r.status_code == 401 and "totp" not in r.get_json(), "falsches Passwort mit Code: 401 ohne totp")
code = totp.code(geheim, time.time() + 30)          # nächster Zeitschritt; der jetzige ist schon benutzt
r = login(c, code=code)
check(r.status_code == 200 and r.get_json()["ok"], "außen mit Code: 200")
check(c.get("/api/daten").status_code == 200, "außen mit Code: Sitzung frei")
check(login(client(app, AUSSEN), code=code).status_code == 401, "derselbe Code zweimal: 401")
check(login(client(app, AUSSEN), code=totp.code(geheim, time.time() + 60)).status_code == 401, "Code +2 Schritte: 401")

# LAN-Sitzung darf nicht von außen benutzt werden
cookie = lan.get_cookie("cme_session")
dieb = client(app, AUSSEN)
dieb.set_cookie("cme_session", cookie.value)
check(dieb.get("/api/daten").status_code == 401, "LAN-Sitzung von außen: 401")
check(dieb.get("/api/auth/info").get_json()["user"] is None, "LAN-Sitzung von außen: info ohne Benutzer")
check(lan.get("/api/daten").status_code == 200, "LAN-Sitzung im LAN weiter frei")

# extern wieder aus: auch die Sitzung von außen ist gesperrt
check(lan.put("/api/zugriff", json={"extern": False}).status_code == 200, "extern ausschalten")
check(c.get("/api/daten").status_code == 403, "Sitzung von außen bei extern aus: 403")
check(lan.put("/api/zugriff", json={"extern": True}).status_code == 200, "extern wieder an")

# TOTP entfernen: nur mit Passwort, schaltet extern aus
r = lan.delete("/api/zugriff/totp", json={"passwort": "falsch"})
check(r.status_code == 403 and db.get("anmeldung", {}).get("totp") == geheim, "Entfernen mit falschem Passwort: 403")
r = lan.delete("/api/zugriff/totp", json={"passwort": PW})
check(r.status_code == 200, "Entfernen mit Passwort: 200")
check("totp" not in db.get("anmeldung", {}) and db.get("anmeldung", {}).get("hash")
      and db.get("zugriff", {}).get("extern") is False, "TOTP weg, extern aus, Passwort bleibt")
check(login(client(app, AUSSEN)).status_code == 403, "danach außen wieder 403")

# Nur Administratoren
nicht = client(app, LAN)
with nicht.session_transaction() as sess:
    sess["user"] = {"name": "x", "email": "", "provider": "Pocket", "admin": False}
check(nicht.put("/api/zugriff", json={"extern": False}).status_code == 403, "Nicht-Admin: PUT 403")
check(nicht.delete("/api/zugriff/totp", json={"passwort": PW}).status_code == 403, "Nicht-Admin: DELETE 403")
check(client(app, LAN).get("/api/zugriff").status_code == 401, "ohne Anmeldung: 401")

# ---------- mit CME_WEB_PASS: wie bisher ----------
from werkzeug.middleware.proxy_fix import ProxyFix
cfg2 = Path(tempfile.mkdtemp())
for einmal in (True, False):
    a = app_mit(cfg2, web_pass="x", einmal=einmal)
    check(isinstance(a.wsgi_app, ProxyFix), f"CME_WEB_PASS (einmal_dir={einmal}): ProxyFix wie bisher")
    c = client(a, AUSSEN)
    check(c.get("/hooks/ip", headers={"X-Forwarded-For": "8.8.8.8"}).get_json()["ip"] == "8.8.8.8",
          "CME_WEB_PASS: XFF von jeder Adresse wie bisher")
    check(login(c, "x").status_code == 200, "CME_WEB_PASS: Anmeldung von außen ohne Code")
    for m, p in (("get", "/api/zugriff"), ("put", "/api/zugriff"), ("post", "/api/zugriff/totp/start"),
                 ("post", "/api/zugriff/totp/bestaetigen"), ("delete", "/api/zugriff/totp")):
        check(getattr(c, m)(p, json={}).status_code == 404, f"CME_WEB_PASS: {m.upper()} {p} 404")
print("alles ok")
