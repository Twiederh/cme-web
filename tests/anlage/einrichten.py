"""Testanlage über die Schnittstelle von cme-web einrichten, wie es die Oberfläche macht. Mehrfach aufrufbar."""
import json
import os
import time
from pathlib import Path
import urllib.error
import urllib.request

HOST_IP = os.environ["HOST_IP"]
WEB = os.environ.get("WEB", f"http://{HOST_IP}:8080")
ANSCHLUESSE = {"21": "Thomas", "22": "Küche", "23": "Büro"}
GRUPPEN = {"30": ["21", "22"]}
GERAETE = {"LABa": "21", "LABb": "21", "LABc": "22", "LABd": "23"}
TELEFONE = {"LABgig": "21"}
# Adressen <name>@anlage.test (Tab Benutzer, Abläufe D). notruf zeigt absichtlich auf 110: Ein Anruf von draußen
# darf trotzdem nie den Notruf erreichen (Ablauf D7).
ADRESSEN = {"anna@anlage.test": "21", "notruf@anlage.test": "110"}
# Zweiter Standort mit Proxy (Abläufe P): Kopplung wie später die Oberfläche (T2). los.sh gibt den öffentlichen
# Schlüssel des Proxys als STANDORT_PUB, standort.json landet im Volume, das standort-wg unter /data/wg sieht.
STANDORT_NAME = "Außenstelle"
STANDORT_WG = Path("/standort-wg")
STANDORT_ID = 0
# Am zweiten Standort (hinter dem Proxy): Anschluss 41 mit zwei Telefonen, ein Telefon der 21 (Abläufe P)
STANDORT_ANSCHLUESSE = {"41": "Außenstelle"}
STANDORT_TELEFONE = {"LABs1": "41", "LABs2": "41", "LABs3": "21"}
# Fritz!Box-Leitung am zweiten Standort (Attrappe fritz/, Konto fritz1): Rufnummer und Ziel von draußen
FRITZ_LEITUNG, FRITZ_NR = "Fritz Außenstelle", "+496181900"


def ruf(methode: str, pfad: str, daten=None, schluessel: str = "") -> dict:
    r = urllib.request.Request(WEB + pfad, method=methode, data=None if daten is None else json.dumps(daten).encode(),
                               headers={"Content-Type": "application/json", "Authorization": f"Bearer {schluessel}"})
    try:
        with urllib.request.urlopen(r, timeout=35) as a:
            return json.loads(a.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{methode} {pfad}: {e.code} {e.read().decode()[:300]}") from None


def einrichten() -> tuple[str, dict[str, tuple[str, str]]]:
    """(App-Schlüssel, {Gerät: (Nummer, Kennwort)})"""
    for _ in range(60):
        try:
            urllib.request.urlopen(WEB + "/healthz", timeout=2).read()
            break
        except OSError:
            time.sleep(1)
    da = ruf("GET", "/api/anlage")
    for nr, name in ANSCHLUESSE.items():
        if nr not in {a["nummer"] for a in da["anschluesse"]}:
            ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": name, "standort": 1})
    for nr, wer in GRUPPEN.items():
        if nr not in {g["nummer"] for g in da["gruppen"]}:
            ruf("PUT", f"/api/anlage/gruppe/{nr}", {"neu": True, "name": "Alle", "mitglieder": wer, "sekunden": 20})
    haben = {g["name"] for g in ruf("GET", "/api/phoneapp/mobiles")["devices"]}
    for art, liste in (("app", GERAETE), ("telefon", TELEFONE)):
        for name, nr in liste.items():
            if name not in haben:
                ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": art})
    benutzer = {u["key"]: u["numbers"] for u in ruf("GET", "/api/users")["users"]}
    for adresse, nr in ADRESSEN.items():
        if benutzer.get(adresse) != [nr]:
            ruf("PUT", f"/api/users/{adresse}", {"numbers": [nr]})
    for _ in range(60):                       # Asterisk braucht beim ersten Start etwas
        if not ruf("GET", "/api/anlage")["meldung"]:
            break
        time.sleep(1)
    else:
        raise RuntimeError(ruf("GET", "/api/anlage")["meldung"])
    telefone = dict(TELEFONE)
    if os.environ.get("STANDORT_PUB"):
        global STANDORT_ID
        STANDORT_ID = standort_koppeln()
        da = ruf("GET", "/api/anlage")
        for nr, name in STANDORT_ANSCHLUESSE.items():
            if nr not in {a["nummer"] for a in da["anschluesse"]}:
                ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": name, "standort": STANDORT_ID})
        for name, nr in STANDORT_TELEFONE.items():
            if name not in haben:
                ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": "telefon"})
        telefone.update(STANDORT_TELEFONE)
    key = ruf("GET", "/api/phoneapp")["token"]
    kennwort = {}
    for name, nr in GERAETE.items():
        i = ruf("GET", f"/client/v1/info?ext={nr}&device={name}", schluessel=key)
        kennwort[name] = (nr, i["mobile_auth"]["password"])
    for name, nr in telefone.items():
        if name in haben:                     # das Kennwort eines Telefons gibt es nur einmal zu sehen
            ruf("POST", f"/api/phoneapp/mobiles/{name}/password", {})
        kennwort[name] = (nr, ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")["password"])
    return key, kennwort


def standort_koppeln() -> int:
    """Standort „Außenstelle“ anlegen und mit dem Proxy koppeln; standort.json für standort-wg. Gibt die ID zurück."""
    da = ruf("GET", "/api/anlage")
    sid = next((x["id"] for x in da["standorte"] if x["name"] == STANDORT_NAME), None)
    if sid is None:
        sid = ruf("PUT", "/api/anlage/standort/neu", {"name": STANDORT_NAME, "vorwahl": "6181", "notruf_leitung": None})["id"]
    for _ in range(60):                       # der Dienst wg der Zentrale legt seinen Schlüssel beim Start ab
        try:
            k = ruf("POST", f"/api/anlage/standort/{sid}/proxy", {"wg_pub": os.environ["STANDORT_PUB"]})
            break
        except RuntimeError as e:
            if ": 503 " not in str(e):
                raise
            time.sleep(1)
    else:
        raise RuntimeError("Tunnel der Zentrale nicht bereit (zentrale.pub fehlt)")
    kopplung = {"zentrale_url": WEB, "token": k["token"], "wg_ip": k["wg_ip"], "zentrale_pub": k["zentrale_pub"],
                "zentrale_wg_ip": k["zentrale_wg_ip"], "endpunkt": f"{HOST_IP}:51820", "sip_domain": k["sip_domain"]}
    tmp = STANDORT_WG / ".standort.json.tmp"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(kopplung, f)
    tmp.replace(STANDORT_WG / "standort.json")
    return sid


def fritz_leitung(sid: int) -> int:
    """Fritz!Box-Leitung am Standort sid anlegen (mehrfach aufrufbar), Rufnummer FRITZ_NR -> 41, 41 wählt über sie
    hinaus. Nicht in einrichten(): die Abläufe A rechnen mit den Leitungen 1 und 2 (leitungen_anlegen), deshalb erst
    danach. Gibt die ID zurück."""
    def lid():
        return next((x["id"] for x in ruf("GET", "/api/anlage")["leitungen"] if x["name"] == FRITZ_LEITUNG), None)
    if lid() is None:
        ruf("PUT", "/api/anlage/leitung/neu", {"name": FRITZ_LEITUNG, "art": "fritzbox", "standort": sid,
                                               "host": os.environ["FRITZ"], "benutzer": "fritz1",
                                               "kennwort": os.environ["AMT_KENNWORT"]})
    nr = lid()
    if FRITZ_NR not in {x["e164"] for x in ruf("GET", "/api/anlage")["rufnummern"]}:
        ruf("PUT", f"/api/anlage/rufnummer/{FRITZ_NR}", {"neu": True, "leitung": nr, "ziel": "41"})
    ruf("PUT", "/api/anlage/anschluss/41", {"name": STANDORT_ANSCHLUESSE["41"], "standort": sid, "abgehend": FRITZ_NR})
    return nr
