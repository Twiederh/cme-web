"""
waehlplan.py - Wählplan für Asterisk als eigene Anlage (ANLAGE=asterisk)

Reine Funktionen: Daten aus der Datenbank -> Text der Datei cme/extensions_anlage.conf. Die festen Kontexte
(anrufer, zum-geraet, holen) stehen in asterisk/etc-anlage/extensions.conf.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

KLINGELN = 60       # Sekunden, einzelner Anschluss
KOPF = "; von cme-web erzeugt, Änderungen gehen verloren\n"


@dataclass(frozen=True)
class Daten:
    """Zeilen der Tabellen als dicts; mitglieder einer Gruppe ist schon eine Liste"""
    standorte: list
    anschluesse: list
    gruppen: list
    rufnummern: list
    leitungen: list


def text(name: str) -> str:
    """Anzeigename für den Wählplan: alles, was dort eine Bedeutung hat, wird ein Leerzeichen"""
    return re.sub(r"\s+", " ", re.sub(r"[^\w .'&+/@-]", " ", str(name or ""))).strip()[:60]


def _klingeln(nummern: list[str], sekunden: int) -> str:
    # r: Asterisk meldet dem Anrufer das Klingeln selbst. b: Nummer und Anrufer am Kanal zum Gerät (zum-geraet)
    ziele = "&".join(f"PJSIP/{n}@kamailio" for n in nummern)
    return f" same => n,Dial({ziele},{int(sekunden)},rb(zum-geraet^s^1(${{GERAET}})))"


def extensions(d: Daten) -> str:
    out = [KOPF + "[von-geraet]",
           "; Übernehmen (INVITE mit Replaces) braucht ein vorhandenes Ziel, der Wählplan läuft dabei nicht",
           "exten => uebernehmen,1,Hangup(21)",
           "exten => *8,1,Goto(holen,s,1)"]
    for a in d.anschluesse:
        out += [f"exten => {a['nummer']},1,Gosub(anrufer,s,1)", _klingeln([a["nummer"]], KLINGELN), " same => n,Hangup()"]
    for g in d.gruppen:
        out += [f"exten => {g['nummer']},1,Gosub(anrufer,s,1)", _klingeln(g["mitglieder"], g["sekunden"]),
                " same => n,Hangup()"]
    out += ["", "; Nummer und Name am Kanal eines Anschlusses, für den Anrufer und den Angerufenen", "[anschluss]"]
    for a in d.anschluesse:
        n = a["nummer"]
        out += [f"exten => {n},1,Set(ANLAGE_NR={n})", f" same => n,Set(CALLERID(num)={n})",
                f" same => n,Set(CALLERID(name)={text(a['name']) or n})", " same => n,Return()"]
    out += ["exten => _X!,1,Hangup(21)"]
    return "\n".join(out) + "\n"
