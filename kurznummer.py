"""Kurznummern für externe Rufnummern (Schatten-Rufnummernplan, nur ohne CME).

Jede Rufnummer kann eine interne Kurznummer (3–4 Ziffern) haben; gewählt führt sie zum selben Ziel wie die volle Nummer.
Eingabe als feste Zahl oder als Muster: jedes X ist die Ziffer an derselben Stelle vom Ende der Rufnummer
(XXX + …4191286 → 286, 1XX + …4191078 → 178). Standardmuster im DB-Dokument `kurznummern` = {"muster": "XXX"}.
"""
from __future__ import annotations

import re

RE_MUSTER = re.compile(r"[1-9X][0-9X]{2,3}")
RE_KURZ = re.compile(r"[1-9][0-9]{2,3}")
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


def pruefen(kurz: str) -> str:
    if kurz[:1] == "0" and re.fullmatch(r"[0-9]{3,4}", kurz):
        raise KurzError(f"Kurznummer {kurz} beginnt mit 0 – Muster wie 1XX verwenden.")
    if not RE_KURZ.fullmatch(kurz):
        raise KurzError("Kurznummer: 3 oder 4 Ziffern, nicht mit 0 am Anfang.")
    if re.fullmatch(r"11[0-9]", kurz):
        raise KurzError(f"Kurznummer {kurz}: 110 bis 119 sind gesperrt.")
    return kurz


def eingabe(wert: str, e164: str) -> str:
    w = str(wert or "").strip().upper()
    if not w:
        return ""
    if "X" in w:
        w = aus_muster(muster_normal(w), e164)
    return pruefen(w)


def frei(kurz: str, belegt: dict[str, str]) -> None:
    if kurz in belegt:
        raise KurzError(f"Kurznummer {kurz} ist schon {belegt[kurz]}.")


def vorschau(rufnummern: list[dict], muster: str, belegt: dict[str, str]) -> list[dict]:
    """Kurznummern nach `muster` für alle Rufnummern ohne; Konflikte stehen in `fehler`"""
    muster = muster_normal(muster)
    if not muster:
        return []
    belegt = {**belegt, **{r["kurz"]: f"Kurznummer von {r['e164']}" for r in rufnummern if r.get("kurz")}}
    out = []
    for r in rufnummern:
        if r.get("kurz"):
            continue
        kurz, fehler = aus_muster(muster, r["e164"]), ""
        try:
            frei(pruefen(kurz), belegt)
            belegt[kurz] = f"Kurznummer von {r['e164']}"
        except KurzError as e:
            fehler = str(e)
        out.append({"e164": r["e164"], "kurz": kurz, "fehler": fehler})
    return out


def standard(db) -> str:
    return str((db.get(DOKUMENT, {}) or {}).get("muster") or "")


def standard_setzen(db, muster: str) -> str:
    m = muster_normal(muster)
    db.put(DOKUMENT, {"muster": m})
    return m
