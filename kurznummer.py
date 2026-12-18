"""Standardmuster für die interne Nummer eines Anschlusses (Schattennummer seiner Rufnummer, nur ohne CME).

Jedes X ist die Ziffer an derselben Stelle vom Ende der Rufnummer (XXX + …4191286 → 286, 1XX + …4191078 → 178). Die
Oberfläche (static/anlage.js, `ausMuster`) schlägt damit beim Anlegen eines Anschlusses die interne Nummer vor.
Standardmuster im DB-Dokument `kurznummern` = {"muster": "XXX"}.
"""
from __future__ import annotations

import re

RE_MUSTER = re.compile(r"[1-9X][0-9X]{2,3}")
DOKUMENT = "kurznummern"


class KurzError(ValueError):
    pass


def muster_normal(muster: str) -> str:
    m = str(muster or "").strip().upper()
    if m and not RE_MUSTER.fullmatch(m):
        raise KurzError("Muster: 3 bis 4 Zeichen aus Ziffern und X, nicht mit 0 am Anfang.")
    return m


def aus_muster(muster: str, e164: str) -> str:
    ziffern = re.sub(r"[^0-9]", "", e164)[-len(muster):].rjust(len(muster), "0")
    return "".join(z if c == "X" else c for c, z in zip(muster, ziffern))


def standard(db) -> str:
    return str((db.get(DOKUMENT, {}) or {}).get("muster") or "")


def standard_setzen(db, muster: str) -> str:
    m = muster_normal(muster)
    db.put(DOKUMENT, {"muster": m})
    return m
