"""Testanlage über die Schnittstelle von cme-web einrichten, wie es die Oberfläche macht. Mehrfach aufrufbar."""
import json
import os
import time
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
    key = ruf("GET", "/api/phoneapp")["token"]
    kennwort = {}
    for name, nr in GERAETE.items():
        i = ruf("GET", f"/client/v1/info?ext={nr}&device={name}", schluessel=key)
        kennwort[name] = (nr, i["mobile_auth"]["password"])
    for name, nr in TELEFONE.items():
        if name in haben:                     # das Kennwort eines Telefons gibt es nur einmal zu sehen
            ruf("POST", f"/api/phoneapp/mobiles/{name}/password", {})
        kennwort[name] = (nr, ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")["password"])
    return key, kennwort
