"""Wählplan für Asterisk aus den Daten von cme-web (waehlplan.py)"""
import os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from waehlplan import Daten, extensions


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def daten(namen=("Thomas", "Küche")):
    return Daten(standorte=[{"id": 1, "name": "Zentrale", "vorwahl": "6187", "notruf_leitung": None}],
                 anschluesse=[{"nummer": "21", "name": namen[0], "standort": 1, "abgehend": None},
                              {"nummer": "22", "name": namen[1], "standort": 1, "abgehend": None}],
                 gruppen=[{"nummer": "30", "name": "Alle", "mitglieder": ["21", "22"], "sekunden": 25}],
                 rufnummern=[], leitungen=[])


def kontexte(text):
    out, name = {}, ""
    for z in text.splitlines():
        if m := re.match(r"\[([\w-]+)\]$", z):
            name = m.group(1)
            assert name not in out, "Kontext doppelt"
            out[name] = []
        elif z and not z.startswith(";"):
            out[name].append(z)
    return out


k = kontexte(extensions(daten()))
nummern = [m.group(1) for z in k["von-geraet"] if (m := re.match(r"exten => ([^,]+),1,", z))]
check(sorted(nummern) == sorted(["21", "22", "30", "*8", "uebernehmen"]), f"je Nummer ein Eintrag: {nummern}")
t = "\n".join(k["von-geraet"])
check("Dial(PJSIP/21@kamailio,60," in t, "Anschluss klingelt an allen Geräten über Kamailio")
check("Dial(PJSIP/21@kamailio&PJSIP/22@kamailio,25," in t, "Gruppe klingelt gemeinsam, eigene Dauer")
for z in k["von-geraet"]:
    if re.match(r"exten => (21|22|30),1,", z):
        check(z.endswith("Gosub(anrufer,s,1)"), "zuerst wird der Anrufer geprüft: " + z)
a = k["anschluss"]
check("exten => _X!,1,Hangup(21)" in a, "unbekannter Anrufer wird abgelehnt")
check(any("CALLERID(name)=Küche" in z for z in a), "Anzeigename aus dem Anschluss")

# Namen können keine Zeilen und keine Ausdrücke einschleusen
gut = extensions(daten())
for boese in ("A\nexten => 99,1,System(x)", "A\r\n[neu]", "A;B", "A,B)", "A${SHELL(x)}", "A$[1+1]", 'A"B', "A\\", "#include x"):
    x = extensions(daten((boese, "Küche")))
    check(len(x.splitlines()) == len(gut.splitlines()), f"keine zusätzliche Zeile: {boese!r}")
    z = next(z for z in x.splitlines() if "CALLERID(name)=" in z)
    wert = z.split("CALLERID(name)=", 1)[1]
    check(wert.endswith(")") and not re.search(r"[$;,\[\]{}()\"\\#]", wert[:-1]), f"nur Text: {wert}")

check(kontexte(extensions(Daten([], [], [], [], []))).keys() >= {"von-geraet", "anschluss"}, "leere Anlage: Kontexte da")
print("ok")
