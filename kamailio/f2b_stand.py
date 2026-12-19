#!/usr/bin/env python3
"""Stand von fail2ban als JSON für die Oberflächen (gesperrte Adressen, letzte Fehlversuche).

  f2b_stand.py [--datei <Ziel>] <Bereich>=<Datei mit Zeilen „<Zeit> … F2B: <Grund> von <IP>“> …

Ohne --datei auf die Standardausgabe (Dienste-Agent, agent.py /sperren), mit --datei atomar in die Datei
(Stack push-zentrale, f2b.sh dienst). Nur Standardbibliothek und das Python-Modul von fail2ban."""
import json
import os
import re
import sys
import time

VERSUCHE = 50
SPERRE = re.compile(r"^(\S+)\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \+ (-?\d+) =")
VERSUCH = re.compile(r"^(?:(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) )?.*?F2B: (.*) von ([0-9A-Fa-f.:]+)$")


def _zeit(text):
    try:
        return int(time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S")))
    except (TypeError, ValueError, OverflowError):
        return None


def sperren(zeilen):
    """Antwort auf `get <jail> banip --with-time`: "<IP> \\t<Beginn> + <Sekunden> = <Ende>", Dauer < 0 = für immer"""
    aus = []
    for z in zeilen:
        m = SPERRE.match(str(z).strip())
        if m:
            seit, dauer = _zeit(m[2]), int(m[3])
            aus.append({"ip": m[1], "seit": seit, "bis": seit + dauer if seit and dauer >= 0 else None})
    return sorted(aus, key=lambda s: -(s["seit"] or 0))


def versuche(bereich, datei):
    try:
        with open(datei, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 32768))
            zeilen = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    treffer = [m for m in map(VERSUCH.match, zeilen) if m][-VERSUCHE:]
    return [{"bereich": bereich, "zeit": _zeit(m[1]), "grund": m[2][:200], "ip": m[3]} for m in treffer]


def fragen():
    """{Jail: gesperrte Adressen} oder None, wenn fail2ban nicht läuft"""
    try:
        from fail2ban.client.csocket import CSocket
        s = CSocket("/var/run/fail2ban/fail2ban.sock", timeout=5)
        try:
            def frage(*b):
                rc, antwort = s.send(list(b))
                if rc:
                    raise RuntimeError(str(antwort))
                return antwort
            jails = [j.strip() for j in dict(frage("status"))["Jail list"].split(",") if j.strip()]
            return {j: sperren(frage("get", j, "banip", "--with-time")) for j in jails}
        finally:
            s.close()
    except Exception as e:  # noqa: BLE001 – läuft nicht oder startet gerade
        print(f"fail2ban nicht erreichbar ({type(e).__name__})", file=sys.stderr)
        return None


def stand(quellen, jails):
    alle = [v for b, d in quellen for v in versuche(b, d)]
    alle.sort(key=lambda v: -(v["zeit"] or 0))
    return {"zeit": int(time.time()), "an": jails is not None,
            "sperren": [{"jail": j, **s} for j, liste in (jails or {}).items() for s in liste],
            "jails": list(jails or {}), "versuche": alle[:VERSUCHE]}


def main(argv):
    ziel = argv[1] if argv[:1] == ["--datei"] else None
    quellen = [a.split("=", 1) for a in (argv[2:] if ziel else argv)]
    text = json.dumps(stand(quellen, fragen()), ensure_ascii=False)
    if not ziel:
        print(text)
        return
    neu = ziel + ".neu"
    with open(neu, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(neu, 0o644)
    os.replace(neu, ziel)


if __name__ == "__main__":
    main(sys.argv[1:])
