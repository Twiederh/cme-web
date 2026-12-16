"""Zertifikat per HTTP-01, Haken nach der Ausstellung, A-Eintrag-Warnung (acme.py, anlage_asterisk.gateway_namen_setzen).
Start: python3 tests/test_acme_http.py"""
import datetime, os, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import acme as A


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# lego_args
A.LEGO = "/usr/local/bin/lego"
dom = ["a.example.de"]
h = A.lego_args("/d", "x@example.de", "", dom, "1.1.1.1:53", False, False, 120, "http")
check(h == ["/usr/local/bin/lego", "--accept-tos", "--email", "x@example.de", "--path", "/d", "--http", "--http.port",
            ":8089", "--key-type", "ec256", "--domains", "a.example.de", "run"], f"HTTP-Argumente {h}")
check("--dns" not in h and "--dns.resolvers" not in h and "--dns.propagation-wait" not in h, "kein DNS bei HTTP")
check(A.lego_args("/d", "x@example.de", "", dom, "", False, True, methode="http")[-4:] ==
      ["renew", "--days", "30", "--no-random-sleep"], "renew bei HTTP")
try:
    A.lego_args("/d", "x@example.de", "", ["*.example.de"], "", False, False, methode="http")
    check(False, "Platzhalter bei HTTP")
except A.AcmeError:
    check(True, "Platzhalter bei HTTP abgelehnt")
try:
    A.lego_args("/d", "x@example.de", "allinkl", dom, "", False, False, methode="ftp")
    check(False, "unbekannte Methode")
except A.AcmeError:
    check(True, "unbekannte Methode abgelehnt")
# bisherige Argumentliste (CME-Stack) unverändert
heute = ["/usr/local/bin/lego", "--accept-tos", "--email", "x@example.de", "--path", "/d", "--dns", "allinkl", "--key-type",
         "ec256", "--dns.resolvers", "1.1.1.1:53", "--dns.propagation-wait", "120s",
         "--server", "https://acme-staging-v02.api.letsencrypt.org/directory", "--domains", "a.example.de",
         "--domains", "b.example.de", "run"]
check(A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de", "b.example.de"], "1.1.1.1:53", True, False) == heute,
      "ohne methode identisch zu vorher")
check("ipv64" in A.PROVIDERS and A.PROVIDERS["ipv64"][1] == ["IPV64_API_KEY"], "ipv64 in der Anbieterliste")

# A-Eintrag
orig = A.aufloesen
A.aufloesen = lambda d, zeitlimit=4.0: ["192.168.1.5"] if d == "ok.example.de" else (["8.8.8.8"] if d == "falsch.example.de" else [])
check(A.a_warnung(["ok.example.de"], "192.168.1.5") == "", "A-Eintrag passt: keine Warnung")
w = A.a_warnung(["ok.example.de", "falsch.example.de", "weg.example.de"], "192.168.1.5")
check("falsch.example.de" in w and "weg.example.de" in w and "ok.example.de" not in w, "Warnung nennt nur die falschen Namen")
check(A.a_warnung(["falsch.example.de"], "") == "", "ohne HOST_IP keine Warnung")

# Ablauf mit Attrappe
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
d = Path(tempfile.mkdtemp())
k = ec.generate_private_key(ec.SECP256R1())
n = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ok.example.de")])
now = datetime.datetime.now(datetime.timezone.utc)
c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
     .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=90))
     .add_extension(x509.SubjectAlternativeName([x509.DNSName("ok.example.de")]), False).sign(k, hashes.SHA256()))
(d / "src.crt").write_bytes(c.public_bytes(serialization.Encoding.PEM))
(d / "src.key").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
lego = d / "lego"
lego.write_text(f"""#!/bin/sh
ALLE="$*"
while [ $# -gt 0 ]; do [ "$1" = --path ] && P=$2; shift; done
echo "$ALLE" > {d}/aufruf
[ -f {d}/scheitern ] && {{ echo "Port 80 nicht erreichbar"; exit 1; }}
mkdir -p "$P/certificates" && cp {d}/src.crt "$P/certificates/ok.example.de.crt" && cp {d}/src.key "$P/certificates/ok.example.de.key"
""")
os.chmod(lego, 0o755)
A.LEGO = str(lego)
import flask
app = flask.Flask("test_acme_http")
cfg, data = d / "cfg", d / "data"
cfg.mkdir(); data.mkdir()
A.register(app, True, cfg, data)
web = app.test_client()
os.environ["HOST_IP"] = "192.168.1.5"
body = {"methode": "http", "domains": "ok.example.de", "email": "x@example.de"}
r = web.post("/api/acme", json=body).get_json()
check(r["ok"] and "warnung" not in r, "HTTP speichern ohne Anbieter, A-Eintrag passt")
r = web.post("/api/acme", json={**body, "domains": "falsch.example.de"}).get_json()
check(r["ok"] and "falsch.example.de" in r["warnung"], "falscher A-Eintrag: Warnung, kein Fehler")
r = web.post("/api/acme", json={**body, "domains": "weg.example.de"}).get_json()
check(r["ok"] and r["warnung"], "nicht auflösbar: Warnung")
check(web.post("/api/acme", json={**body, "domains": "*.example.de"}).status_code == 400, "Platzhalter bei HTTP abgelehnt (Speichern)")
check(web.post("/api/acme", json={**body, "methode": "x"}).status_code == 400, "unbekannte Methode abgelehnt (Speichern)")
web.post("/api/acme", json=body)
check(web.get("/api/acme").get_json()["settings"]["methode"] == "http", "Methode gespeichert")

gerufen = []
A.nach_ausstellung[:] = [lambda dm: gerufen.append(("a", dm)), lambda dm: 1 / 0, lambda dm: gerufen.append(("c", dm))]


def warten():
    for _ in range(80):
        st = web.get("/api/acme").get_json()
        if not st["state"]["running"]:
            return st
        time.sleep(0.1)


(d / "scheitern").write_text("")
web.post("/api/acme/issue")
st = warten()
check(st["state"]["ok"] is False and gerufen == [] and not (data / "tls" / "cert.pem").exists(),
      "gescheitert: kein Haken, kein Zertifikat")
check("--http" in (d / "aufruf").read_text() and "--dns" not in (d / "aufruf").read_text(), "lego mit --http gerufen")
(d / "scheitern").unlink()
web.post("/api/acme/issue")
st = warten()
check(st["state"]["ok"] is True and (data / "tls" / "cert.pem").exists(), "ausgestellt")
check(gerufen == [("a", ["ok.example.de"]), ("c", ["ok.example.de"])], "alle Haken mit den Domains, Fehler im Haken stört nicht")

# Einstellungen von früher ohne methode: DNS
from db import open_db
cfg2, data2 = d / "cfg2", d / "data2"
cfg2.mkdir(); data2.mkdir()
open_db(cfg2).put("cme-acme", {"domains": ["ok.example.de"], "provider": "allinkl", "email": "x@example.de", "env": {}})
app2 = flask.Flask("t2")
A.register(app2, True, cfg2, data2)
w2 = app2.test_client()
check(w2.get("/api/acme").get_json()["settings"]["methode"] == "dns", "ohne Feld methode = dns")
w2.post("/api/acme/issue")
for _ in range(50):
    if not w2.get("/api/acme").get_json()["state"]["running"]:
        break
    time.sleep(0.1)
check("--dns allinkl" in (d / "aufruf").read_text() and "--http" not in (d / "aufruf").read_text(), "altes Setup: DNS")
r = w2.post("/api/acme", json={"domains": "ok.example.de", "provider": "allinkl", "email": "x@example.de"}).get_json()
check(r == {"ok": True}, "DNS-Speichern wie vorher (keine Warnung)")

# Haken: Gateway-Name über den Agent
import anlage_asterisk as AA


class Agent:
    def __init__(self):
        self.calls = []

    def aufruf(self, m, p, daten=None, zeitlimit=5):
        self.calls.append((m, p, daten))
        return {}


cfg3 = d / "cfg3"
cfg3.mkdir()
for v in ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN"):
    os.environ.pop(v, None)
ag = Agent()
check(AA.gateway_namen_setzen(cfg3, ["sip.example.de", "x.example.de"], ag) is True, "Name neu: Agent gerufen")
check(ag.calls == [("PUT", "/umgebung", {"SIP_GW_NAME": "sip.example.de", "SIP_PUBLIC_DOMAIN": "sip.example.de"})],
      f"PUT /umgebung mit beiden Schlüsseln {ag.calls}")
check(AA.gateway_namen_setzen(cfg3, ["sip.example.de"], ag) is False and len(ag.calls) == 1, "gleicher Name: kein zweiter Aufruf")
check(AA.gateway_namen_setzen(cfg3, ["neu.example.de"], ag) is True and len(ag.calls) == 2, "anderer Name: Aufruf")
os.environ["SIP_GW_NAME"] = os.environ["SIP_PUBLIC_DOMAIN"] = "env.example.de"
check(AA.gateway_namen_setzen(d / "cfg4", ["env.example.de"], ag) is False, "Umgebung hat den Namen schon")
check(AA.gateway_namen_setzen(cfg3, ["*.example.de"], ag) is False, "Platzhalter nie als Gateway-Name")
check(AA.gateway_namen_setzen(cfg3, ["a.example.de"], None) is False, "ohne AGENT_URL nichts")


class Kaputt:
    def aufruf(self, *a, **k):
        raise RuntimeError("Agent weg")


try:
    AA.gateway_namen_setzen(cfg3, ["b.example.de"], Kaputt())
    check(False, "Fehler wird durchgereicht")
except RuntimeError:
    check(open_db(cfg3).get("cme-acme", {}).get("gw_gesetzt") == "neu.example.de", "Agent-Fehler: Marke nicht gesetzt (nächster Versuch)")
print("alles ok")
