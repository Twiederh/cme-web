"""Abläufe des Ende-zu-Ende-Tests der Installation, laufen im „Server“ (Container cmeinst-server, siehe los.sh) als
root, nur Standardbibliothek. Umgebung von los.sh: ALT, NEU, KAPUTT (Versionen = Image-Tags), REGISTRY (<ip>:<port>),
TRAEFIK_BILD (Traefik in der Registry), PEBBLE (ACME-Adresse der Test-CA), NAME (Name des Servers bei Pebble).

Reihenfolge: I1 Installation, I3 Passwort (vor I2: ohne eigenes Passwort lässt cme-web keine API-Aufrufe zu, der
Anschluss für I2 braucht sie), I2 zweiter Lauf, I4 Modul, I5 Update, I6 kaputtes Update, I7 Zurück, I8 (Server-Seite;
die Netz-Seite prüft los.sh von einem anderen Container aus), I9 vorbereiten (VERWALTUNG_NETZE ohne das äußere Netz).
Dann prüft los.sh I9 von außen (tests/installation/pruefer.py) und ruft `ablaeufe.py i10` auf: I10 Zertifikat per
HTTP-01, I11 vorbereiten (zweiter Faktor, Verwaltung von außen an); zuletzt I11 von außen und `ablaeufe.py i12`:
I12 Einrichtungsassistent bis zum Echotest (Test-Telefon aus tests/anlage/sipclient.py, im Server unter /anlage).
Zwischen den Aufrufen liegt der Stand in ZUSTAND (eigenes Passwort, Geheimnis des zweiten Faktors; nur im Test).
"""
import http.cookiejar
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ZIEL = Path("/opt/cme-anlage")
QUELLE = ZIEL / "quelle"          # unter CME_ZIEL: der Agent sieht den Ordner unter demselben Pfad
ALT, NEU, KAPUTT = os.environ["ALT"], os.environ["NEU"], os.environ["KAPUTT"]
REGISTRY = os.environ["REGISTRY"]
INSTALL_UMGEBUNG = {
    "CME_ZIEL": str(ZIEL),
    "CME_QUELLE": str(QUELLE),
    "IMAGE_PREFIX": f"{REGISTRY}/twiederh",
    "AGENT_REGISTRY_HTTP": "1",
    "CME_PRUEFUNG_ARCH": "0",
    "AGENT_GESUND_WARTEN": "120",
    "TRAEFIK_IMAGE": os.environ["TRAEFIK_BILD"],
}
# Nur für den Test, landen in I1 in .env: lego fragt Pebble statt Let's Encrypt und traut dessen Test-CA. Die Datei
# legt I9 ins Volume config (cme-web: /data/asterisk).
TEST_UMGEBUNG = {"CME_ACME_SERVER": os.environ["PEBBLE"], "LEGO_CA_CERTIFICATES": "/data/asterisk/pebble-ca.pem"}
NAME = os.environ["NAME"]
ZUSTAND = Path("/tmp/cmeinst-zustand.json")
AUFTRAG_FRIST = 900


def schritt(name, text):
    print(f"✓ {name} {text}", flush=True)


class Gescheitert(Exception):
    pass


def pruefe(bedingung, name, text):
    if not bedingung:
        raise Gescheitert(f"{name}: {text}")


def befehl(args, umgebung=None, frist=1800):
    r = subprocess.run(args, capture_output=True, text=True, timeout=frist,
                       env=None if umgebung is None else {**os.environ, **umgebung})
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def installieren():
    return befehl(["bash", "/installation/install.sh"], INSTALL_UMGEBUNG)


def env():
    werte = {}
    for z in (ZIEL / ".env").read_text().splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", z)
        if m:
            v = m.group(2)
            werte[m.group(1)] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == "'" else v
    return werte


def quelle(*shas):
    """Versionsliste wie die GitHub-API (neueste zuerst) und je Version die Compose-Datei."""
    liste = []
    for i, sha in enumerate(shas):
        (QUELLE / sha).mkdir(parents=True, exist_ok=True)
        shutil.copy("/installation/docker-compose.yml", QUELLE / sha / "docker-compose.yml")
        shutil.copy("/installation/traefik/traefik.yml", QUELLE / sha / "traefik.yml")
        liste.append({"sha": sha, "commit": {"message": f"Testversion {i}",
                                             "committer": {"date": f"2026-12-{16 - i:02d}T12:00:00Z"}}})
    QUELLE.mkdir(parents=True, exist_ok=True)
    (QUELLE / "versionen.json").write_text(json.dumps(liste))


def inspect(container, vorlage):
    rc, out = befehl(["docker", "inspect", "-f", vorlage, container])
    return out.strip() if rc == 0 else None


def warten(bedingung, frist, takt=3):
    ende = time.monotonic() + frist
    while True:
        try:
            if bedingung():
                return True
        except (OSError, urllib.error.URLError, ValueError):
            pass
        if time.monotonic() > ende:
            return False
        time.sleep(takt)


# -- cme-web -----------------------------------------------------------------------------------------------------

class _OhneUmleitung(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None             # urllib meldet die Umleitung dann als HTTPError mit Code 30x


def _json(roh: bytes) -> dict:
    try:
        return json.loads(roh or b"{}")
    except ValueError:
        return {}               # z. B. eine HTML-Seite


class Web:
    def __init__(self):
        self.basis = f"http://{env()['HOST_IP']}:{env().get('WEB_PORT') or 8080}"
        self.neu()

    def neu(self):
        self.kekse = http.cookiejar.CookieJar()
        self.oeffner = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.kekse))
        self.direkt = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.kekse), _OhneUmleitung())

    def ruf(self, methode, pfad, daten=None, umleiten=True):
        """(Status, JSON oder {}); umleiten=False: einer Umleitung nicht folgen, dann {"location": …}"""
        r = urllib.request.Request(self.basis + pfad, method=methode,
                                   data=None if daten is None else json.dumps(daten).encode(),
                                   headers={"Content-Type": "application/json"})
        try:
            with (self.oeffner if umleiten else self.direkt).open(r, timeout=40) as a:
                return a.status, _json(a.read())
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                return e.code, {"location": e.headers.get("Location", "")}
            return e.code, _json(e.read())

    def gesund(self):
        try:
            with urllib.request.urlopen(self.basis + "/healthz", timeout=4) as a:
                return a.status == 200
        except (OSError, urllib.error.URLError):
            return False

    def anmelden(self, passwort):
        self.neu()
        return self.ruf("POST", "/auth/local", {"username": "admin", "password": passwort})

    def anschluesse(self):
        s, d = self.ruf("GET", "/api/anlage")
        if s != 200:
            raise Gescheitert(f"GET /api/anlage: {s} {d}")
        return {a["nummer"] for a in d["anschluesse"]}

    def anschluss_anlegen(self, nr, name):
        s, d = self.ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": name, "standort": 1})
        if s != 200:
            raise Gescheitert(f"Anschluss {nr} anlegen: {s} {d}")


# -- Agent -------------------------------------------------------------------------------------------------------

def agent(methode, pfad, daten=None, frist=60):
    e = env()
    r = urllib.request.Request(f"http://{e['NETZ']}.13:9095{pfad}", method=methode,
                               data=None if daten is None else json.dumps(daten).encode(),
                               headers={"Authorization": f"Bearer {e['AGENT_TOKEN']}",
                                        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=frist) as a:
            return a.status, json.loads(a.read() or b"{}")
    except urllib.error.HTTPError as x:
        return x.code, json.loads(x.read() or b"{}")


def agent_bereit():
    return warten(lambda: agent("GET", "/status")[0] == 200, 180)


def auftrag_abwarten(aid):
    """Endstand eines Auftrags; der Agent wird nach Update und Zurück ersetzt, kurze Ausfälle sind normal."""
    stand = {}

    def fertig():
        s, a = agent("GET", f"/auftrag/{aid}")
        if s == 200:
            stand.update(a)
        return stand.get("zustand") in ("fertig", "fehler")

    if not warten(fertig, AUFTRAG_FRIST, takt=5):
        raise Gescheitert(f"Auftrag {aid} nicht fertig: {stand}")
    return stand


def agent_auf(sha):
    """Der Nachfolger hat den Agent mit dem Image der Version neu erstellt, und er antwortet."""
    return warten(lambda: (inspect("cme-anlage-agent", "{{.Config.Image}}") or "").endswith(":" + sha)
                  and agent("GET", "/status")[0] == 200, 180)


def anmeldung_zaehler():
    """Fehlversuche und Sperre aus dem DB-Dokument `anmeldung` (gelesen im laufenden cme-web, ohne Geheimnisse)"""
    rc, out = befehl(["docker", "exec", "-e", "PYTHONPATH=/app", "cme-anlage-web", "python3", "-c",
                      "import json, os; from db import open_db; "
                      "d = open_db(os.environ.get('VM_CONFIG_DIR', '/data/asterisk')).get('anmeldung', {}); "
                      "print(json.dumps({k: d.get(k) for k in ('fehl_passwort', 'fehl_code', 'sperre_bis')}))"])
    if rc != 0:
        raise Gescheitert(f"Dokument anmeldung nicht lesbar: {out}")
    return json.loads(out.strip().splitlines()[-1])


def i11_nach():
    """Nach dem Prüfer: die Proben von außen haben die Fehlversuchssperre nicht ausgelöst"""
    z = anmeldung_zaehler()
    pruefe(not z.get("sperre_bis") and (z.get("fehl_passwort") or 0) == 0 and (z.get("fehl_code") or 0) <= 1,
           "I11", f"Fehlversuche nach den Proben: {z} (erwartet: kein Passwortfehler, höchstens 1 Codefehler)")
    schritt("I11", f"Fehlversuchssperre nicht ausgelöst: {z}")


def volume_von(container, ziel):
    """Name des Volumes, das im Container unter ziel hängt (nicht raten: ein falscher Name legte ein leeres an)."""
    for m in json.loads(inspect(container, "{{json .Mounts}}") or "[]"):
        if m.get("Destination") == ziel and m.get("Type") == "volume":
            return m["Name"]
    raise Gescheitert(f"{container}: kein Volume unter {ziel}")


def im_volume(volume, *befehl_):
    """Befehl in einem kurzlebigen Container mit dem Volume unter /v (Image der Version alt, nur lesend)."""
    rc, out = befehl(["docker", "run", "--rm", "--network", "none", "-v", f"{volume}:/v:ro", "--entrypoint",
                      befehl_[0], f"{REGISTRY}/twiederh/cme-web:{ALT}", *befehl_[1:]])
    if rc != 0:
        raise Gescheitert(f"{befehl_} im Volume {volume}: {out}")
    return out


def web_version_label():
    return inspect("cme-anlage-web", '{{index .Config.Labels "cmeinst.version"}}')


# -- Abläufe -----------------------------------------------------------------------------------------------------

def i1():
    quelle(ALT)
    rc, out = installieren()
    Path("/tmp/install-1.log").write_text(out)
    pruefe(rc == 0, "I1", f"install.sh Exit {rc}:\n{out[-3000:]}")
    m = re.search(r"Einmal-Passwort: (\S{12}) ", out)
    pruefe(m is not None, "I1", "Einmal-Passwort fehlt in der Ausgabe")
    web = Web()
    pruefe(web.gesund(), "I1", "/healthz antwortet nicht mit 200")
    e = env()
    pruefe(e.get("IMAGE_TAG") == ALT, "I1", f"IMAGE_TAG {e.get('IMAGE_TAG')} statt alt")
    pruefe(inspect("cme-anlage-agent", "{{.State.Running}}") == "true", "I1", "Agent läuft nicht")
    # Testeinstellungen dauerhaft in .env: Der Agent wird nach Update und Zurück neu erstellt, dabei liest Compose sie
    # aus .env (der Nachfolger kennt die Umgebung von install.sh nicht). Danach ist .env für I2 fest.
    with open(ZIEL / ".env", "a") as f:
        for k in ("CME_QUELLE", "AGENT_REGISTRY_HTTP", "AGENT_GESUND_WARTEN"):
            f.write(f"{k}={INSTALL_UMGEBUNG[k]}\n")
        for k, v in TEST_UMGEBUNG.items():
            f.write(f"{k}={v}\n")
    pruefe(e.get("TRAEFIK_IMAGE") == INSTALL_UMGEBUNG["TRAEFIK_IMAGE"], "I1", "TRAEFIK_IMAGE nicht in .env")
    pruefe(inspect("cme-anlage-traefik", "{{.State.Running}}") == "true", "I1", "Traefik läuft nicht")
    schritt("I1", f"Installation Exit 0, /healthz 200, Einmal-Passwort in der Ausgabe, Version alt ({ALT[:7]})")
    return web, m.group(1)


def i1b(einmal):
    """Zweiter Lauf, bevor jemand sich anmeldet: dasselbe Einmal-Passwort, Datei unverändert."""
    config = volume_von("cme-anlage-web", "/data/asterisk")
    vorher = im_volume(config, "cat", "/v/einmal-passwort")
    pruefe(vorher.strip() == einmal, "I1b", "Datei einmal-passwort passt nicht zur Ausgabe")
    rc, out = installieren()
    Path("/tmp/install-1b.log").write_text(out)
    pruefe(rc == 0, "I1b", f"zweiter Lauf Exit {rc}:\n{out[-3000:]}")
    m = re.search(r"Einmal-Passwort: (\S{12}) ", out)
    pruefe(m is not None and m.group(1) == einmal, "I1b", "Ausgabe nennt nicht dasselbe Einmal-Passwort")
    pruefe(im_volume(config, "cat", "/v/einmal-passwort") == vorher, "I1b", "Datei einmal-passwort verändert")
    schritt("I1b", "zweiter Lauf vor der Anmeldung: dasselbe Einmal-Passwort, Datei unverändert")


def i3(web, einmal):
    s, d = web.anmelden(einmal)
    pruefe(s == 200 and d.get("passwort_setzen") is True, "I3", f"Anmeldung mit Einmal-Passwort: {s} {d}")
    s, d = web.ruf("GET", "/api/anlage")
    pruefe(s == 403, "I3", f"API vor dem eigenen Passwort: {s} statt 403")
    eigen = secrets.token_urlsafe(15)      # zufällig, steht nirgends
    s, d = web.ruf("POST", "/api/auth/passwort", {"alt": einmal, "neu": eigen})
    pruefe(s == 200 and d.get("ok"), "I3", f"Passwort setzen: {s} {d}")
    s, d = web.anmelden(einmal)
    pruefe(s == 401, "I3", f"Einmal-Passwort nach dem eigenen: {s} statt 401")
    s, d = web.anmelden(eigen)
    pruefe(s == 200 and d.get("passwort_setzen") is False, "I3", f"Anmeldung mit eigenem Passwort: {s} {d}")
    dateien = im_volume(volume_von("cme-anlage-web", "/data/asterisk"), "ls", "/v").split()
    pruefe("cme-web.db" in dateien and "einmal-passwort" not in dateien, "I3",
           f"im Volume config: {dateien} (verlangt: cme-web.db da, einmal-passwort weg)")
    schritt("I3", "Anmeldung mit Einmal-Passwort, eigenes gesetzt, Einmal-Passwort danach abgelehnt (401)")
    return eigen


def i2(web):
    web.anschluss_anlegen("21", "Thomas")
    pruefe("21" in web.anschluesse(), "I2", "Anschluss 21 nicht angelegt")
    env_vorher = (ZIEL / ".env").read_bytes()
    compose_vorher = (ZIEL / "docker-compose.yml").read_bytes()
    rc, out = installieren()
    Path("/tmp/install-2.log").write_text(out)
    pruefe(rc == 0, "I2", f"zweiter Lauf Exit {rc}:\n{out[-3000:]}")
    pruefe((ZIEL / ".env").read_bytes() == env_vorher, "I2", ".env verändert")
    pruefe((ZIEL / "docker-compose.yml").read_bytes() == compose_vorher, "I2", "docker-compose.yml verändert")
    pruefe("Einmal-Passwort:" not in out and "eigenen Passwort" in out, "I2",
           "Ausgabe nennt ein Einmal-Passwort statt des eigenen")
    pruefe(warten(web.gesund, 120), "I2", "/healthz nach dem zweiten Lauf")
    pruefe("21" in web.anschluesse(), "I2", "Anschluss 21 nach dem zweiten Lauf weg")
    schritt("I2", "zweiter Lauf Exit 0, .env und Compose-Datei byteweise gleich, Anschluss 21 noch da")


def i4():
    pruefe(agent_bereit(), "I4", "Agent antwortet nicht")
    s, d = agent("PUT", "/module", {"an": ["sprache"]}, frist=600)
    pruefe(s == 200, "I4", f"Modul sprache an: {s} {d}")
    pruefe(warten(lambda: inspect("cme-anlage-sprache", "{{.State.Running}}") == "true", 60), "I4",
           "cme-anlage-sprache läuft nicht")
    pruefe("COMPOSE_PROFILES=sprache" in (ZIEL / ".env").read_text().splitlines(), "I4", "COMPOSE_PROFILES nicht gesetzt")
    s, d = agent("PUT", "/module", {"an": []}, frist=600)
    pruefe(s == 200, "I4", f"Modul sprache aus: {s} {d}")
    pruefe(inspect("cme-anlage-sprache", "{{.State.Status}}") is None, "I4", "cme-anlage-sprache noch vorhanden")
    schritt("I4", "Modul sprache an → Container läuft, aus → Container weg")


def i5(web, eigen):
    quelle(NEU, ALT)
    s, d = agent("POST", "/update", {"version": NEU}, frist=120)
    pruefe(s == 202, "I5", f"Update auf neu: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a.get("zustand") == "fertig", "I5", f"Auftrag: {a}")
    pruefe(agent_auf(NEU), "I5", "Agent nicht auf neu erneuert")
    s, st = agent("GET", "/status")
    pruefe(st.get("version") == NEU, "I5", f"Version {st.get('version')} statt neu")
    pruefe(web_version_label() == "neu", "I5", f"cme-web nicht aus dem neuen Image (Label {web_version_label()!r})")
    pruefe(warten(web.gesund, 120), "I5", "/healthz nach dem Update")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I5", f"Anmeldung nach dem Update: {s} {d}")
    pruefe("21" in web.anschluesse(), "I5", "Anschluss 21 nach dem Update weg")
    s, d = agent("GET", "/sicherungen")
    namen = [x["name"] for x in d.get("sicherungen", [])]
    pruefe(any(n.endswith(f"-{ALT[:7]}.tar.gz") for n in namen), "I5", f"keine Sicherung der alten Version: {namen}")
    pruefe((ZIEL / "version").read_text().split()[0] == NEU, "I5", "Datei version nicht neu")
    # Daten nach dem Update: dürfen nach „Zurück“ (I7) nicht mehr da sein
    web.anschluss_anlegen("22", "Küche")
    schritt("I5", f"Update auf neu ({NEU[:7]}) fertig, Agent erneuert, Anschluss 21 da, Sicherung {namen[-1]}")


def i6(web, eigen):
    config = volume_von("cme-anlage-web", "/data/asterisk")
    aufnahmen = volume_von("cme-anlage-web", "/data/aufnahme")
    pruefe({"21", "22"} <= web.anschluesse(), "I6", "vorher: Anschlüsse 21/22 fehlen")
    pruefe("kaputt-war-hier" not in im_volume(config, "ls", "/v").split(), "I6", "Markierung schon vorher da")
    quelle(KAPUTT, NEU, ALT)
    s, d = agent("POST", "/update", {"version": KAPUTT}, frist=120)
    pruefe(s == 202, "I6", f"Update auf kaputt: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a.get("zustand") == "fehler" and f"Zurück auf {NEU[:7]}" in a.get("meldung", ""), "I6",
           f"kein automatisches Zurück: {a}")
    pruefe(not a.get("meldung", "").endswith("meldet sich aber auch dort nicht."), "I6", f"alte Version krank: {a}")
    s, st = agent("GET", "/status")
    pruefe(st.get("version") == NEU, "I6", f"Version {st.get('version')} statt neu")
    pruefe(env().get("IMAGE_TAG") == NEU, "I6", "IMAGE_TAG in .env nicht zurück")
    pruefe((inspect("cme-anlage-web", "{{.Config.Image}}") or "").endswith(":" + NEU), "I6", "cme-web nicht auf neu")
    pruefe(warten(web.gesund, 120), "I6", "/healthz nach dem Zurück")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I6", f"Anmeldung nach dem Zurück: {s} {d}")
    # Die kaputte Version lief wirklich und hat Anschluss 22 gelöscht (Spur im Volume aufnahmen, nicht gesichert) …
    spur = im_volume(aufnahmen, "cat", "/v/kaputt-lief")
    pruefe("geloescht=1" in spur, "I6", f"kaputte Version hat die Daten nicht geändert: {spur!r}")
    # … und das Zurück hat den Stand der Sicherung wiederhergestellt. Das kaputte Image hat kein tar: Ein Einspielen
    # damit wäre gescheitert, gelungen ist es also mit dem Image der Version neu.
    pruefe({"21", "22"} <= web.anschluesse(), "I6", "Anschlüsse 21/22 nach dem Zurück nicht wieder da")
    pruefe("kaputt-war-hier" not in im_volume(config, "ls", "/v").split(), "I6", "Markierung der kaputten Version noch da")
    schritt("I6", "Update auf kaputt (löschte Anschluss 22) → automatisch zurück auf neu, gesund, 22 wieder da, "
            "Markierung weg, Einspielen ohne das kaputte Image")


def i7(web, eigen):
    s, d = agent("POST", "/zurueck", frist=120)
    pruefe(s == 202, "I7", f"Zurück: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a.get("zustand") == "fertig", "I7", f"Auftrag: {a}")
    pruefe(agent_auf(ALT), "I7", "Agent nicht auf alt erneuert")
    s, st = agent("GET", "/status")
    pruefe(st.get("version") == ALT, "I7", f"Version {st.get('version')} statt alt")
    pruefe(not web_version_label(), "I7", "cme-web noch aus dem neuen Image")
    pruefe(warten(web.gesund, 120), "I7", "/healthz nach dem Zurück")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I7", f"Anmeldung nach dem Zurück: {s} {d}")
    da = web.anschluesse()
    pruefe("21" in da and "22" not in da, "I7", f"Daten nicht von vor dem Update: Anschlüsse {sorted(da)}")
    schritt("I7", f"Zurück auf alt ({ALT[:7]}), Anschluss 21 da, 22 (nach dem Update angelegt) weg")


def i8_server():
    host = env()["HOST_IP"]
    for adresse in (host, "127.0.0.1"):
        try:
            socket.create_connection((adresse, 9095), timeout=3).close()
            raise Gescheitert(f"I8: Agent unter {adresse}:9095 erreichbar")
        except OSError:
            pass
    schritt("I8", f"Agent auf dem Server unter {host}:9095 und 127.0.0.1:9095 nicht erreichbar")


# -- B2: Zugriff, Zertifikat, zweiter Faktor --------------------------------------------------------------------

def in_volume_schreiben(volume, pfad, inhalt):
    """Datei ins Volume (lesbar für alle, cme-web läuft als uid 10001)"""
    r = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "--user", "0", "-v", f"{volume}:/v",
                        "--entrypoint", "sh", f"{REGISTRY}/twiederh/cme-web:{ALT}", "-c",
                        f'cat >"/v/{pfad}" && chmod 0644 "/v/{pfad}"'], input=inhalt, capture_output=True, timeout=120)
    if r.returncode != 0:
        raise Gescheitert(f"{pfad} ins Volume {volume}: {r.stderr.decode(errors='replace')}")


def traefik_datei():
    """Dynamische Datei von Traefik (cme.yml, JSON), wie cme-web sie geschrieben hat"""
    return json.loads(im_volume(volume_von("cme-anlage-traefik", "/data/traefik"), "cat", "/v/dyn/cme.yml"))


def env_von(container):
    return dict(z.split("=", 1) for z in json.loads(inspect(container, "{{json .Config.Env}}") or "[]") if "=" in z)


def zert(port, sni=None):
    """Zertifikat, das unter HOST_IP:port ausgeliefert wird: {serial, issuer, san} oder None"""
    args = ["openssl", "s_client", "-connect", f"{env()['HOST_IP']}:{port}"] + (["-servername", sni] if sni else [])
    try:
        r = subprocess.run(args, input=b"", capture_output=True, timeout=15)
        x = subprocess.run(["openssl", "x509", "-noout", "-serial", "-issuer", "-ext", "subjectAltName"],
                           input=r.stdout, capture_output=True, timeout=15)
    except subprocess.TimeoutExpired:
        return None
    if x.returncode != 0:
        return None
    text = x.stdout.decode(errors="replace")
    serial = re.search(r"^serial=(\S+)", text, re.M)
    issuer = re.search(r"^issuer=(.*)$", text, re.M)
    return {"serial": serial.group(1) if serial else "", "issuer": issuer.group(1) if issuer else "",
            "san": re.findall(r"DNS:([^,\s]+)", text)}


def von_pebble(z):
    return bool(z) and "Pebble" in z["issuer"] and z["san"] == [NAME]


def i9_vorbereiten(web, eigen):
    """Nur das innere Netz des Servers und localhost gelten als Verwaltungsnetze: Das äußere Testnetz (Prüfer) ist
    öffentlich. Die eigene Adresse (Anfragen des Servers an HOST_IP:8080 kommen mit Absender HOST_IP an, wie über
    einen SSH-Tunnel) steht nicht in der Liste: cme-web nimmt sie immer dazu (VPS, Finding 1 der Fix-Welle)."""
    e = env()
    netze = f"{e['NETZ']}.0/24,127.0.0.0/8"
    pruefe(agent_bereit(), "I9", "Agent antwortet nicht")
    s, d = agent("PUT", "/umgebung", {"VERWALTUNG_NETZE": netze}, frist=600)
    pruefe(s == 200, "I9", f"VERWALTUNG_NETZE setzen: {s} {d}")
    pruefe(env_von("cme-anlage-web").get("VERWALTUNG_NETZE") == netze, "I9", "cme-web nicht mit VERWALTUNG_NETZE neu erzeugt")
    pruefe(warten(web.gesund, 120), "I9", "/healthz nach dem Setzen")

    def liste_neu():
        lan = traefik_datei()["http"]["middlewares"]["cme-lan"]["ipAllowList"]["sourceRange"]
        return f"{e['HOST_IP']}/32" in lan and not any(n.startswith("172.16.") for n in lan)
    pruefe(warten(liste_neu, 60), "I9", "Traefik-Datei ohne die neuen Netze")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I9", f"Anmeldung aus dem Server (HOST_IP:8080): {s} {d}")
    with urllib.request.urlopen(web.basis + "/", timeout=20) as a:      # Umleitung auf /login, die Seite selbst
        pruefe(a.status == 200, "I9", f"http://HOST_IP:8080/ aus dem Server: {a.status}")
    # Test-CA für lego (Ablauf I10); cme-web liest sie erst beim Ausstellen
    in_volume_schreiben(volume_von("cme-anlage-web", "/data/asterisk"), "pebble-ca.pem",
                        Path("/pebble/ca.pem").read_bytes())
    time.sleep(3)       # Traefik beobachtet die Datei, liest sie aber nicht im selben Augenblick
    schritt("I9", f"vorbereitet: VERWALTUNG_NETZE={netze} (ohne HOST_IP), Traefik-Datei mit HOST_IP/32, aus dem "
            f"Server über HOST_IP:8080 erreichbar (200, Anmeldung)")


def i10(web, eigen):
    pruefe({k: env_von("cme-anlage-web").get(k) for k in TEST_UMGEBUNG} == TEST_UMGEBUNG, "I10",
           f"cme-web ohne die Testumgebung für lego: {env_von('cme-anlage-web')}")
    traefik_start = inspect("cme-anlage-traefik", "{{.State.StartedAt}}")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I10", f"Anmeldung: {s} {d}")
    s, d = web.ruf("POST", "/api/acme", {"methode": "http", "domains": NAME, "email": "x@example.de", "auto": True})
    pruefe(s == 200 and d.get("ok"), "I10", f"Einstellungen speichern: {s} {d}")
    s, d = web.ruf("POST", "/api/acme/issue", {})
    pruefe(s == 200 and d.get("ok"), "I10", f"Ausstellen: {s} {d}")
    # Nach der Ausstellung setzt cme-web über den Agent SIP_GW_NAME: Kamailio und cme-web werden neu erzeugt
    if not warten(lambda: env_von("cme-anlage-kamailio").get("SIP_GW_NAME") == NAME
                  and env_von("cme-anlage-kamailio").get("SIP_PUBLIC_DOMAIN") == NAME
                  and env_von("cme-anlage-web").get("SIP_GW_NAME") == NAME
                  and inspect("cme-anlage-kamailio", "{{.State.Running}}") == "true", 400, takt=5):
        try:
            stand = web.ruf("GET", "/api/acme")
        except (OSError, urllib.error.URLError) as x:
            stand = x
        raise Gescheitert(f"I10: SIP_GW_NAME nicht gesetzt (Zertifikat: {stand})")
    pruefe(warten(web.gesund, 180), "I10", "/healthz nach dem Neuerzeugen")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I10", f"Anmeldung nach dem Neuerzeugen: {s} {d}")
    s, d = web.ruf("GET", "/api/acme")
    c = d.get("cert") or {}
    pruefe(s == 200 and c.get("names") == [NAME] and "Pebble" in c.get("issuer", ""), "I10", f"Zertifikat in cme-web: {d}")
    z443, z5061 = {}, {}
    pruefe(warten(lambda: von_pebble(z443.update(zert(443, NAME) or {}) or z443), 60, takt=2), "I10",
           f"443 liefert nicht das Zertifikat von Pebble: {z443}")
    pruefe(warten(lambda: von_pebble(z5061.update(zert(5061) or {}) or z5061), 90, takt=3), "I10",
           f"Kamailio (5061) liefert nicht das Zertifikat von Pebble: {z5061} (Protokoll: docker logs cme-anlage-kamailio)")
    schritt("I10", f"ausgestellt per HTTP-01: 443 und 5061 mit {z443['issuer']}, Name {NAME}, Seriennummer "
            f"{z443['serial'][:12]}…; Kamailio mit SIP_GW_NAME neu erzeugt")

    # Zweite Ausstellung: kein Neustart, neue Seriennummer auf 443 binnen 30 s, Kamailio per tls.reload
    kamailio_start = inspect("cme-anlage-kamailio", "{{.State.StartedAt}}")
    traefik_start2 = inspect("cme-anlage-traefik", "{{.State.StartedAt}}")
    _, d = web.ruf("GET", "/api/acme")
    zeit_vorher = (d.get("state") or {}).get("time")
    s, d = web.ruf("POST", "/api/acme/issue", {})
    pruefe(s == 200 and d.get("ok"), "I10", f"zweites Ausstellen: {s} {d}")
    stand = {}
    gestartet = []

    def fertig():
        # erst werten, wenn der neue Auftrag zu sehen war (running) oder schon mit neuer Zeit fertig ist; sonst
        # zählte noch der Stand der ersten Ausstellung
        s, d = web.ruf("GET", "/api/acme")
        stand.clear()
        stand.update(d.get("state") or {})
        if stand.get("running") or (stand.get("time") and stand.get("time") != zeit_vorher):
            gestartet.append(1)
        return s == 200 and bool(gestartet) and not stand.get("running")
    pruefe(warten(fertig, 300, takt=2) and stand.get("ok") is True, "I10", f"zweites Ausstellen: {stand}")
    ende = time.monotonic()
    neu443 = {}
    pruefe(warten(lambda: von_pebble(neu443.update(zert(443, NAME) or {}) or neu443)
                  and neu443["serial"] != z443["serial"], 30, takt=1), "I10",
           f"443: keine neue Seriennummer binnen 30 s ({neu443})")
    dauer = time.monotonic() - ende
    neu5061 = {}
    pruefe(warten(lambda: von_pebble(neu5061.update(zert(5061) or {}) or neu5061)
                  and neu5061["serial"] == neu443["serial"], 90, takt=3), "I10",
           f"5061: neues Zertifikat nicht übernommen ({neu5061}, erwartet {neu443['serial']})")
    pruefe(inspect("cme-anlage-traefik", "{{.State.StartedAt}}") == traefik_start2, "I10", "Traefik neu gestartet")
    pruefe(inspect("cme-anlage-kamailio", "{{.State.StartedAt}}") == kamailio_start, "I10", "Kamailio neu gestartet")
    traefik_gleich = inspect("cme-anlage-traefik", "{{.State.StartedAt}}") == traefik_start
    schritt("I10", f"zweite Ausstellung: neue Seriennummer auf 443 nach {dauer:.0f} s, auf 5061 ebenso, ohne Neustart "
            f"von Traefik und Kamailio (Traefik seit vor der ersten Ausstellung {'ohne' if traefik_gleich else 'mit'} Neustart)")


def i11_vorbereiten(web, eigen):
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I11", f"Anmeldung: {s} {d}")
    s, d = web.ruf("GET", "/api/zugriff")
    pruefe(s == 200 and d.get("zertifikat") is True, "I11", f"Zertifikat aus I10 nicht erkannt: {s} {d}")
    s, d = web.ruf("PUT", "/api/zugriff", {"extern": True, "passwort": eigen})
    pruefe(s == 400 and "zweiten Faktor" in d.get("error", ""), "I11", f"extern ohne Faktor: {s} {d} statt 400")
    s, d = web.ruf("POST", "/api/zugriff/totp/start", {})
    pruefe(s == 200 and d.get("geheimnis") and d.get("otpauth", "").startswith("otpauth://totp/"), "I11",
           f"Einrichten: {s} {d}")
    geheim = d["geheimnis"]
    sys.path.insert(0, "/test")
    from pruefer import totp
    schritt_ = int(time.time()) // 30
    s, d = web.ruf("POST", "/api/zugriff/totp/bestaetigen", {"code": totp(geheim, schritt_)})
    pruefe(s == 200 and d.get("ok"), "I11", f"Bestätigen: {s} {d}")
    s, d = web.ruf("PUT", "/api/zugriff", {"extern": True, "passwort": eigen})
    pruefe(s == 200 and d.get("extern") is True, "I11", f"extern an: {s} {d}")

    def offen():
        r = traefik_datei()["http"]["routers"]["cme-web-tls"]["middlewares"]
        return "cme-lan" not in r
    pruefe(warten(offen, 60), "I11", "Traefik-Datei sperrt die Verwaltung noch")
    time.sleep(3)
    ZUSTAND.write_text(json.dumps({"passwort": eigen, "totp": geheim, "schritt": schritt_}))
    schritt("I11", "vorbereitet: zweiter Faktor eingerichtet (Code im Test berechnet), Verwaltung von außen an, "
            "Traefik-Datei ohne Sperrliste")


# -- B3: Einrichtungsassistent ----------------------------------------------------------------------------------

SETUP_ZEILEN = ["einrichtung", "cert", "dns", "ports", "leitung", "notruf", "push", "smtp", "agent", "platz"]


def i12(web, eigen):
    sys.path.insert(0, "/anlage")
    from sipclient import Phone

    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I12", f"Anmeldung: {s} {d}")
    s, d = web.ruf("GET", "/", umleiten=False)
    pruefe(s == 302 and d.get("location", "").endswith("/einrichtung"), "I12", f"GET / vor der Einrichtung: {s} {d}")
    s, d = web.ruf("GET", "/api/einrichtung")
    pruefe(s == 200 and d.get("installation") is True and d["stand"]["abgeschlossen"] is False, "I12",
           f"Stand am Anfang: {s} {d}")
    erf = {x["id"]: x["erfuellt"] for x in d["schritte"]}
    pruefe(erf.get("name") is True, "I12", f"Schritt name nicht erfüllt trotz Zertifikat aus I10: {d['schritte']}")
    schritt("I12", "GET / → 302 auf /einrichtung, Assistent offen, Name erfüllt (Zertifikat aus I10)")

    s, d = web.ruf("GET", "/api/setup")
    zeilen = {z["id"]: z for z in d.get("rows", [])}
    pruefe(s == 200 and [z["id"] for z in d.get("rows", [])] == SETUP_ZEILEN, "I12", f"/api/setup: {s} {list(zeilen)}")
    pruefe(zeilen["agent"]["state"] == "ok", "I12", f"Zeile agent: {zeilen['agent']}")
    pruefe(zeilen["platz"]["state"] in ("ok", "warn"), "I12", f"Zeile platz: {zeilen['platz']}")
    pruefe(zeilen["ports"]["state"] == "off", "I12", f"Zeile ports: {zeilen['ports']}")
    schritt("I12", f"/api/setup: {len(zeilen)} Zeilen, Agent ok, Platz {zeilen['platz']['state']}, Ports aus")

    def setzen(schritt_, zustand, wahl=None):
        s, d = web.ruf("PUT", f"/api/einrichtung/schritt/{schritt_}",
                       {"zustand": zustand, **({"wahl": wahl} if wahl else {})})
        pruefe(s == 200 and d["stand"]["schritte"][schritt_] == zustand, "I12", f"Schritt {schritt_}: {s} {d}")
        return d["stand"]

    setzen("name", "erledigt")
    st = setzen("anbindung", "erledigt", "intern")
    pruefe(st["anbindung"] == "intern", "I12", f"Anbindung: {st}")
    pruefe("21" in web.anschluesse(), "I12", "Anschluss 21 (aus I2) fehlt")
    s, d = web.ruf("PUT", "/api/users/test@example.de", {"numbers": ["21"]})
    pruefe(s == 200 and d.get("ok"), "I12", f"Benutzer anlegen: {s} {d}")
    setzen("nummern", "erledigt")
    for an in (False, True):
        s, d = web.ruf("PUT", "/api/module/voicemail", {"an": an})
        pruefe(s == 200 and d.get("ok"), "I12", f"Modul voicemail {'an' if an else 'aus'}: {s} {d}")
    setzen("module", "erledigt")
    st = setzen("push", "uebersprungen")
    pruefe(not st["abgeschlossen"], "I12", "abgeschlossen vor dem Testanruf")
    schritt("I12", "Schritte name, anbindung (intern), nummern (Benutzer mit 21), module (voicemail aus und an), "
            "push übersprungen")

    s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": "EINapp", "dn": "21", "art": "app"})
    pruefe(s == 200, "I12", f"App EINapp anlegen: {s} {d}")
    s, d = web.ruf("POST", "/api/phoneapp/mobiles/EINapp/onboarding", {})
    pruefe(s == 200 and "<svg" in (d.get("svg") or ""), "I12", f"QR-Code für EINapp: {s} {str(d)[:300]}")
    s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": "EINtest", "dn": "21", "art": "telefon"})
    pruefe(s == 200, "I12", f"Telefon EINtest anlegen: {s} {d}")
    s, z = web.ruf("GET", "/api/phoneapp/mobiles/EINtest/zugang")
    pruefe(s == 200 and z.get("password") and z.get("number") == "21", "I12", f"Zugang EINtest: {s}")
    s, d = web.ruf("POST", "/api/einrichtung/testanruf", {"geraet": "EINtest"})
    pruefe(s == 200 and d.get("nummer") == "*43", "I12", f"Testanruf vorbereiten: {s} {d}")
    schritt("I12", "App EINapp mit QR-Code, Telefon EINtest mit Zugang, Testanruf vorbereitet (*43)")

    host = env()["HOST_IP"]
    tel = Phone("EINtest", "21", z["password"], (host, 5062), z.get("domain") or env().get("SIP_DOMAIN", ""), host, 0, 0x11)
    try:
        # Kamailio liest neue Kennwörter nur alle 20 s ein (kamailio/entrypoint.sh): bis dahin 401, wie ein Telefon
        # gleich nach dem Eintragen der Zugangsdaten
        status = []
        pruefe(warten(lambda: status.append(tel.register()) or status[-1] == 200, 45, takt=3), "I12",
               f"EINtest nicht angemeldet ({status})")

        def angemeldet():
            s, d = web.ruf("GET", "/api/sharedline")
            return s == 200 and any(a.get("name") == "EINtest" and a.get("state") == "angemeldet" for a in d.get("apps", []))
        pruefe(warten(angemeldet, 30, takt=1), "I12", f"EINtest in /api/sharedline nicht angemeldet: {web.ruf('GET', '/api/sharedline')}")
        gespraech = tel.call("*43")
        pruefe(gespraech.wait_state("up", 5), "I12", f"*43: {gespraech.state}, Status {gespraech.status}")
        gehoert = gespraech.hears()
        pruefe(gehoert == {0x11}, "I12", f"EINtest hört {sorted(gehoert)} statt sich selbst (Echo)")
        stand = {}

        def echo():
            s, d = web.ruf("GET", "/api/einrichtung/testanruf")
            stand.update(d)
            return s == 200 and d.get("geraet") == "EINtest" and d.get("echo") is not None
        pruefe(warten(echo, 5, takt=0.5), "I12", f"Echotest nicht erkannt: {stand}")
        gespraech.hangup()
    finally:
        tel.close()
    s, d = web.ruf("GET", "/api/einrichtung")
    pruefe(s == 200 and d["stand"]["abgeschlossen"] is True and d["stand"]["schritte"]["testanruf"] == "erledigt", "I12",
           f"nach dem Echotest: {s} {d.get('stand')}")
    s, d = web.ruf("GET", "/", umleiten=False)
    pruefe(s == 200, "I12", f"GET / nach der Einrichtung: {s} {d}")
    schritt("I12", "EINtest angemeldet, *43 verbunden, hört sich selbst, Echotest erkannt, Assistent abgeschlossen, "
            "GET / → 200")


def main():
    beginn = time.monotonic()
    teil = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if teil == "i11_nach":
            i11_nach()
            return 0
        if teil == "i12":
            i12(Web(), json.loads(ZUSTAND.read_text())["passwort"])
            print(f"Ablauf I12 grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        if teil == "i10":
            eigen = json.loads(ZUSTAND.read_text())["passwort"]
            web = Web()
            i10(web, eigen)
            i11_vorbereiten(web, eigen)
            print(f"Abläufe I10 und I11 (Server) grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        web, einmal = i1()
        i1b(einmal)
        eigen = i3(web, einmal)
        i2(web)
        i4()
        i5(web, eigen)
        i6(web, eigen)
        i7(web, eigen)
        i8_server()
        i9_vorbereiten(web, eigen)
        ZUSTAND.write_text(json.dumps({"passwort": eigen}))
    except Gescheitert as e:
        print(f"✗ {e}", flush=True)
        return 1
    print(f"Abläufe I1–I7, I8 (Server) und I9 (vorbereitet) grün nach {time.monotonic() - beginn:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
