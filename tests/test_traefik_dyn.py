"""Dynamische Traefik-Datei (traefik_dyn.py).
Start: tests/run.sh test_traefik_dyn"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import traefik_dyn as t

NETZE = ["10.0.0.0/8", "192.168.0.0/16"]


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def doc(**kw):
    a = dict(netz="172.31.0", verwaltung_netze=NETZE, extern=False, zertifikat=False)
    a.update(kw)
    return json.loads(t.erzeugen(**a))


# ohne Zertifikat
d = doc()
h = d["http"]
check("tls" not in d, "ohne Zertifikat keine tls.certificates")
check(h["services"]["cme-web"]["loadBalancer"]["servers"][0]["url"] == "http://172.31.0.11:8080", "Dienst cme-web")
check(h["services"]["cme-acme"]["loadBalancer"]["servers"][0]["url"] == "http://172.31.0.11:8089", "Dienst cme-acme")
check(h["routers"]["cme-app"]["priority"] == 100 and "/client/v1/" in h["routers"]["cme-app"]["rule"], "Router cme-app")
check(h["routers"]["cme-acme"]["priority"] == 200 and h["routers"]["cme-acme"]["entryPoints"] == ["web"], "Router cme-acme nur web")
check(h["routers"]["cme-web"]["entryPoints"] == ["web"] and h["routers"]["cme-web-tls"]["entryPoints"] == ["websecure"],
      "HTTP wird bedient, HTTPS mit eigenem Zertifikat")
check(h["routers"]["cme-web-tls"]["tls"] == {}, "websecure mit tls")
check("tls" not in h["routers"]["cme-web"], "web ohne tls")
check(not any("redirectScheme" in m for m in h["middlewares"].values()), "keine Umleitung auf HTTPS")
check("stsSeconds" not in h["middlewares"]["cme-kopf"]["headers"], "kein stsSeconds")
check(h["middlewares"]["cme-rate"]["rateLimit"] == {"average": 10, "burst": 40}, "Ratenbegrenzung")
check(h["middlewares"]["cme-rate-web"]["rateLimit"] == {"average": 50, "burst": 200}, "Verwaltung: großzügigere Ratenbegrenzung")
check(h["routers"]["cme-app"]["middlewares"][0] == "cme-rate", "App-Schnittstelle: strenge Ratenbegrenzung")
check(h["middlewares"]["cme-lan"]["ipAllowList"]["sourceRange"] == NETZE, "erlaubte Netze")
check(h["routers"]["cme-web"]["middlewares"] == ["cme-lan", "cme-rate-web", "cme-kopf"], "Verwaltung nur aus LAN, mit Ratenbegrenzung")
check(h["routers"]["cme-web-tls"]["middlewares"] == ["cme-lan", "cme-rate-web", "cme-kopf"], "HTTPS ebenso")
check("cme-lan" not in h["routers"]["cme-app"]["middlewares"], "cme-app von überall")

# mit Zertifikat
PEM = ("-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----\n", "-----BEGIN PRIVATE KEY-----\nBBB\n-----END PRIVATE KEY-----\n")
d = doc(zertifikat=PEM)
h = d["http"]
check(d["tls"]["certificates"] == [{"certFile": PEM[0], "keyFile": PEM[1]}], "Zertifikat als Inhalt, nicht als Pfad")
check("cme-web" not in h["routers"] and "cme-app" not in h["routers"], "web bedient nichts außer ACME und Umleitung")
u = h["routers"]["cme-umleitung"]
check(u["entryPoints"] == ["web"] and u["priority"] < h["routers"]["cme-acme"]["priority"], "Umleitung hinter ACME")
check(h["middlewares"]["cme-https"]["redirectScheme"]["scheme"] == "https", "Umleitung auf https")
check(h["middlewares"]["cme-kopf"]["headers"]["stsSeconds"] == 31536000, "stsSeconds mit Zertifikat")
check(h["middlewares"]["cme-kopf"]["headers"]["frameDeny"] is True, "Kopfzeilen")

# Verwaltung von außen
d = doc(extern=True)
h = d["http"]
check(h["routers"]["cme-web"]["middlewares"] == ["cme-rate-web", "cme-kopf"], "extern: cme-web ohne Liste, mit Ratenbegrenzung")
check(h["routers"]["cme-app"] == doc()["http"]["routers"]["cme-app"], "extern: cme-app unverändert")

# Gateway-Adresse des Docker-Netzes (docker-proxy, z. B. IPv6-Clients) nie in der Liste
import ipaddress
d = doc(verwaltung_netze=["172.16.0.0/12", "192.168.0.0/16"])
liste = [ipaddress.ip_network(n) for n in d["http"]["middlewares"]["cme-lan"]["ipAllowList"]["sourceRange"]]
drin = lambda ip: any(ipaddress.ip_address(ip) in n for n in liste)
check(not drin("172.31.0.1"), "Gateway 172.31.0.1 ausgeschlossen")
check(drin("172.31.0.2") and drin("172.31.0.0") and drin("172.16.0.1") and drin("172.31.255.255") and drin("192.168.1.5"),
      "übrige Adressen der Netze bleiben erlaubt")
check(doc()["http"]["middlewares"]["cme-lan"]["ipAllowList"]["sourceRange"] == NETZE, "Netz ohne Gateway: Liste unverändert")
try:
    t.erzeugen("172.31.0", ["172.31.0.1/32"], False, False); check(False, "nur das Gateway")
except ValueError:
    check(True, "nur das Gateway als Netz: ValueError statt leerer Liste")

# Netze
for schlecht in (["gibtsnicht"], ["10.0.0.0/33"], []):
    try:
        t.erzeugen("172.31.0", schlecht, False, False)
        check(False, f"ungültig {schlecht}")
    except ValueError:
        check(True, f"ungültiges Netz {schlecht} -> ValueError")
os.environ.pop("VERWALTUNG_NETZE", None)
check("fc00::/7" in t.netze_aus_env(), "Standardnetze")
for leer in ("", "  ", " , "):
    os.environ["VERWALTUNG_NETZE"] = leer
    check(t.netze_aus_env() == t.STANDARD_NETZE.split(","), f"VERWALTUNG_NETZE={leer!r}: Standardnetze")
os.environ["VERWALTUNG_NETZE"] = "10.1.2.3/8, 192.168.1.0/24"
check(t.netze_aus_env() == ["10.1.2.3/8", "192.168.1.0/24"], "VERWALTUNG_NETZE aus Umgebung")
os.environ["VERWALTUNG_NETZE"] = "10.0.0.0/8,mist"
try:
    t.netze_aus_env(); check(False, "Umgebung ungültig")
except ValueError:
    check(True, "ungültige Umgebung -> ValueError")

# Schreiben
dd = tempfile.mkdtemp()
ziel = os.path.join(dd, "dyn", "cme.yml")
kw = dict(netz="172.31.0", verwaltung_netze=NETZE, extern=False, zertifikat=False)
check(t.schreiben(ziel, **kw) is True, "erstes Schreiben: geändert")
check(t.schreiben(ziel, **kw) is False, "zweites Schreiben mit gleichen Werten: False")
check(os.listdir(os.path.dirname(ziel)) == ["cme.yml"], "keine Reste der atomaren Datei")
check(t.schreiben(ziel, **dict(kw, zertifikat=PEM)) is True, "andere Werte: geändert")
check(oct(os.stat(ziel).st_mode)[-3:] == "600", "Datei nur für den Eigentümer lesbar (enthält den Schlüssel)")
PEM2 = (PEM[0].replace("AAA", "CCC"), PEM[1])
check(t.schreiben(ziel, **dict(kw, zertifikat=PEM2)) is True, "erneuertes Zertifikat: Text ändert sich, wird geschrieben")
check(t.schreiben(ziel, **dict(kw, zertifikat=PEM2)) is False, "gleiches Zertifikat: nicht erneut")
check(json.load(open(ziel))["tls"]["certificates"], "Datei enthält Zertifikat")
check(t.erzeugen(**kw) == t.erzeugen(**kw), "deterministisch")

# aktualisieren (Start von cme-web in der Installation)
import db
cfg = tempfile.mkdtemp(); wurzel = Path(tempfile.mkdtemp()); daten = Path(tempfile.mkdtemp())
os.environ.pop("VERWALTUNG_NETZE", None); os.environ.pop("TRAEFIK_IP", None)
check(t.aktualisieren(cfg, wurzel, daten) is None and not (wurzel / "dyn").exists(), "ohne TRAEFIK_IP: nichts geschrieben")
os.environ["TRAEFIK_IP"] = "172.31.7.14"
check(t.aktualisieren(cfg, wurzel / "gibtsnicht", daten) is None, "ohne Ordner traefik: nichts geschrieben")
check(t.aktualisieren(cfg, wurzel, daten) is True, "Installation: Datei geschrieben")
d = json.loads((wurzel / "dyn" / "cme.yml").read_text())
check(d["http"]["services"]["cme-web"]["loadBalancer"]["servers"][0]["url"] == "http://172.31.7.11:8080", "Netz aus TRAEFIK_IP")
check("tls" not in d and "cme-lan" in d["http"]["routers"]["cme-web-tls"]["middlewares"], "ohne Zertifikat, Verwaltung nur aus Netzen")
check(t.aktualisieren(cfg, wurzel, daten) is False, "unverändert: False")
(daten / "tls").mkdir(); (daten / "tls" / "cert.pem").write_text(PEM[0])
check(t.aktualisieren(cfg, wurzel, daten) is False, "nur cert.pem ohne key.pem: kein Zertifikat")
(daten / "tls" / "key.pem").write_text(PEM[1])
check(t.aktualisieren(cfg, wurzel, daten) is True and "tls" in json.loads((wurzel / "dyn" / "cme.yml").read_text()), "mit Zertifikat")
check(json.loads((wurzel / "dyn" / "cme.yml").read_text())["tls"]["certificates"] == [{"certFile": PEM[0], "keyFile": PEM[1]}]
      and oct((wurzel / "dyn" / "cme.yml").stat().st_mode)[-3:] == "600", "Inhalt aus den PEM-Dateien, Datei 0600")
(daten / "tls" / "cert.pem").write_text(PEM2[0])
check(t.aktualisieren(cfg, wurzel, daten) is True, "Erneuerung (neue cert.pem): Datei ändert sich")
os.chmod(daten / "tls" / "key.pem", 0)
if os.geteuid() != 0:
    check(t.aktualisieren(cfg, wurzel, daten) is True and "tls" not in json.loads((wurzel / "dyn" / "cme.yml").read_text()),
          "key.pem nicht lesbar: wie kein Zertifikat")
os.chmod(daten / "tls" / "key.pem", 0o600)
t.aktualisieren(cfg, wurzel, daten)
db.open_db(cfg).put("zugriff", {"extern": True})
check(t.aktualisieren(cfg, wurzel, daten) is True
      and "cme-lan" not in json.loads((wurzel / "dyn" / "cme.yml").read_text())["http"]["routers"]["cme-web-tls"]["middlewares"],
      "zugriff.extern aus der DB: ohne Netzliste")
os.environ["VERWALTUNG_NETZE"] = "10.0.0.0/8,mist"
vorher = (wurzel / "dyn" / "cme.yml").read_text()
check(t.aktualisieren(cfg, wurzel, daten) is None and (wurzel / "dyn" / "cme.yml").read_text() == vorher, "ungültige Netze: Datei bleibt")
# Fix-Runde: Ordner nicht beschreibbar / TRAEFIK_IP kein IPv4: kein Absturz
os.environ.pop("VERWALTUNG_NETZE", None)
ro = Path(tempfile.mkdtemp()); (ro / "dyn").mkdir(); os.chmod(ro / "dyn", 0o500)
if os.geteuid() != 0:
    check(t.aktualisieren(cfg, ro, daten) is None, "nicht beschreibbarer Ordner: None statt Absturz")
else:
    import unittest.mock as m
    with m.patch.object(t, "schreiben", side_effect=PermissionError("x")):
        check(t.aktualisieren(cfg, ro, daten) is None, "nicht beschreibbarer Ordner: None statt Absturz")
os.chmod(ro / "dyn", 0o700)
for schlecht in ("abc", "172.31.0", "172.31.0.300", "::1"):
    os.environ["TRAEFIK_IP"] = schlecht
    check(t.aktualisieren(cfg, ro, daten) is None and not (ro / "dyn" / "cme.yml").exists(), f"TRAEFIK_IP {schlecht!r}: nichts geschrieben")
print("alles ok")
