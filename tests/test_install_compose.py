"""Stack-Datei der Installation (installation/docker-compose.yml) gegen docker-compose.anlage.yml.
Start: tests/run.sh test_install_compose
Das Testimage hat kein PyYAML; die Dateien nutzen nur Einrückung, Listen, Einzeiler {…}/[…] und Kommentare."""
import os, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import agent


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def skalar(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    if s.startswith("["):
        return [skalar(x) for x in s[1:-1].split(",") if x.strip()]
    if s.startswith("{"):
        return {k.strip(): skalar(v) for k, v in (p.split(":", 1) for p in s[1:-1].split(",") if p.strip())}
    return s


def ohne_kommentar(z):
    """Kommentar ab ' #' entfernen, außer in Anführungszeichen."""
    q = None
    for i, c in enumerate(z):
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#" and (i == 0 or z[i - 1] == " "):
            return z[:i]
    return z


def lesen(pfad):
    zeilen = []
    for roh in open(pfad, encoding="utf-8"):
        z = ohne_kommentar(roh.rstrip("\n")).rstrip()
        if z.strip():
            zeilen.append((len(z) - len(z.lstrip()), z.strip()))
    wert, ende = block(zeilen, 0, 0)
    assert ende == len(zeilen), zeilen[ende]
    return wert


def block(zeilen, i, tiefe):
    if zeilen[i][1].startswith("- "):
        liste = []
        while i < len(zeilen) and zeilen[i][0] == tiefe and zeilen[i][1].startswith("- "):
            inhalt = zeilen[i][1][2:]
            if ": " in inhalt and not inhalt.startswith(("\"", "'", "[", "{")):
                # Listeneintrag ist ein Eintrag einer Zuordnung (- subnet: x, darunter weitere Schlüssel)
                zeilen[i] = (tiefe + 2, inhalt)
                eintrag, i = block(zeilen, i, tiefe + 2)
                liste.append(eintrag)
            else:
                liste.append(skalar(inhalt))
                i += 1
        return liste, i
    d = {}
    while i < len(zeilen) and zeilen[i][0] == tiefe:
        schluessel, _, w = zeilen[i][1].partition(":")
        w = w.strip()
        i += 1
        if w:
            d[schluessel] = skalar(w)
        elif i < len(zeilen) and zeilen[i][0] > tiefe:
            d[schluessel], i = block(zeilen, i, zeilen[i][0])
        else:
            d[schluessel] = None
    return d, i


neu = lesen(os.path.join(ROOT, "installation", "docker-compose.yml"))
alt = lesen(os.path.join(ROOT, "docker-compose.anlage.yml"))

check(neu["name"] == "cme", "Projektname cme")
dienste = set(neu["services"])
check(dienste == set(agent.DIENSTE), f"Dienstnamen wie agent.DIENSTE ({sorted(dienste)})")

# Zuordnung Dienst (Installation) -> Dienst (anlage.yml)
ALT = {"web": "anlage-web", "asterisk": "anlage-asterisk", "kamailio": "anlage-kamailio",
       "rtpengine": "anlage-rtpengine", "relay": "anlage-relay", "sprache": "sprache", "recorder": "anlage-recorder"}
# Abweichungen: nur Anmeldung (Einmal-Passwort statt CME_WEB_PASS) und der Agent
ERLAUBT_NEU = {"web": {"AGENT_URL", "AGENT_TOKEN"}}
ERLAUBT_ALT = {"web": {"CME_WEB_USER", "CME_WEB_PASS"}}
for d, a in ALT.items():
    en, ea = set(neu["services"][d]["environment"]), set(alt["services"][a]["environment"])
    check(en - ea == ERLAUBT_NEU.get(d, set()), f"{d}: nur erlaubte neue Variablen ({sorted(en - ea)})")
    check(ea - en == ERLAUBT_ALT.get(d, set()), f"{d}: keine Variable gegenüber anlage.yml verloren ({sorted(ea - en)})")
    check(neu["services"][d]["container_name"] == f"cme-anlage-{d}", f"{d}: Container cme-anlage-{d}")
    for k in ("cpu_shares", "cpus", "network_mode", "cap_add", "ulimits"):
        if k in alt["services"][a]:
            check(neu["services"][d].get(k) == alt["services"][a][k], f"{d}: {k} wie anlage.yml")

check("CME_WEB_PASS" not in neu["services"]["web"]["environment"], "web: kein CME_WEB_PASS")
check(neu["services"]["web"]["environment"]["AGENT_URL"] == "http://${NETZ}.13:9095", "web: AGENT_URL")
check(neu["services"]["web"]["environment"]["AGENT_TOKEN"].startswith("${AGENT_TOKEN"), "web: AGENT_TOKEN aus .env")

# Module: Profile laut agent.MODULE
for modul, dienst in agent.MODULE.items():
    check(neu["services"][dienst].get("profiles") == [modul], f"{dienst}: Profil {modul}")
for d in agent.KERN:
    check("profiles" not in neu["services"][d], f"{d}: Kerndienst ohne Profil")

# Docker-Zugriff nur für den Agent
for d, s in neu["services"].items():
    sock = any("docker.sock" in str(v) for v in s.get("volumes", []))
    check(sock == (d == "agent"), f"{d}: docker.sock {'ja' if sock else 'nein'}")
agent_s = neu["services"]["agent"]
check("ports" not in agent_s, "agent: keine Ports")
check(agent_s["user"] == "0", "agent: root")
check(agent_s["restart"] == "unless-stopped", "agent: restart unless-stopped")
check(agent_s["networks"]["anlage"]["ipv4_address"] == "${NETZ}.13", "agent: feste IP .13")
check(agent_s["command"] == ["python3", "agent.py"], "agent: Startbefehl")
check("${CME_ZIEL:-/opt/cme-anlage}:${CME_ZIEL:-/opt/cme-anlage}" in agent_s["volumes"], "agent: Ziel unter gleichem Pfad")
for k in ("CME_QUELLE", "AGENT_REGISTRY_HTTP", "AGENT_GESUND_WARTEN"):   # nur Ende-zu-Ende-Test, im Betrieb leer
    check(agent_s["environment"].get(k) == "${" + k + ":-}", f"agent: {k} nur aus der Umgebung, sonst leer")
check(neu["services"]["asterisk"]["networks"]["anlage"]["ipv4_address"] == "${NETZ}.10", "asterisk: .10")
check(neu["services"]["web"]["networks"]["anlage"]["ipv4_address"] == "${NETZ}.11", "web: .11")
check(neu["services"]["sprache"]["networks"]["anlage"]["ipv4_address"] == "${NETZ}.12", "sprache: .12")

# Images: fester Tag aus .env, nie latest (außer whisper mit fester Version)
for d, s in neu["services"].items():
    img = s["image"]
    if d == "whisper":
        check(re.fullmatch(r"onerahmet/openai-whisper-asr-webservice:v\d+\.\d+\.\d+", img), f"whisper: feste Version ({img})")
    else:
        check(re.search(r":\$\{IMAGE_TAG:\?[^}]+\}$", img) is not None, f"{d}: Tag ${{IMAGE_TAG:?…}}")
    check("latest" not in img, f"{d}: kein latest")

# Volumes: die gesicherten müssen es geben
for v in agent.VOLUMES:
    check(v in neu["volumes"], f"Volume {v} vorhanden")
for v, wo in (("config", "web"), ("softphone", "web"), ("kamailio", "kamailio"), ("asterisk", "asterisk"), ("spool", "web")):
    check(any(str(x).startswith(v + ":") for x in neu["services"][wo]["volumes"]), f"Volume {v} wird in {wo} benutzt")

# Container ohne Namen des CME-Stacks
for d, s in neu["services"].items():
    check(s["container_name"] == f"cme-anlage-{d}", f"{d}: Containername")
print("alle Prüfungen bestanden")
