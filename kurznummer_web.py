"""Kurznummern: Standardmuster, Vorschau und Anlegen für alle Rufnummern ohne Kurznummer (/api/kurznummern).

Die Quelle liefert die Rufnummern und die belegten Nummern und speichert Kurznummern; im Betrieb ohne CME ist das die
Anlage (anlage_asterisk.register). Die CME (num-exp) ist zurückgestellt.
"""
from __future__ import annotations

from typing import Callable, Protocol

from flask import jsonify, request

import kurznummer


class Quelle(Protocol):
    def liste(self) -> list[dict]: ...                  # [{"e164", "kurz"}]
    def belegt(self) -> dict[str, str]: ...             # Nummer → Beschreibung (ohne die Kurznummern aus liste())
    def setzen(self, neu: dict[str, str]) -> int: ...   # e164 → kurz; Anzahl wirklich gesetzter


def register(app, db, quelle_fn: Callable[[], Quelle]) -> None:
    def fehler(text: str, status: int = 400):
        return jsonify(ok=False, error=text), status

    def muster_aus_anfrage() -> str:
        b = request.get_json(force=True, silent=True)
        b = b if isinstance(b, dict) else {}
        return kurznummer.muster_normal(b["muster"]) if "muster" in b else kurznummer.standard(db)

    def eintraege(muster: str) -> list[dict]:
        q = quelle_fn()
        return kurznummer.vorschau(q.liste(), muster, q.belegt())

    @app.get("/api/kurznummern")
    def kurznummern_get():
        return jsonify(ok=True, muster=kurznummer.standard(db),
                       liste=[{"e164": r["e164"], "kurz": r.get("kurz") or ""} for r in quelle_fn().liste()])

    @app.put("/api/kurznummern")
    def kurznummern_put():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            return fehler("Ungültige Anfrage.")
        try:
            return jsonify(ok=True, muster=kurznummer.standard_setzen(db, b.get("muster", "")))
        except kurznummer.KurzError as e:
            return fehler(str(e))

    @app.post("/api/kurznummern/vorschau")
    def kurznummern_vorschau():
        try:
            return jsonify(ok=True, eintraege=eintraege(muster_aus_anfrage()))
        except kurznummer.KurzError as e:
            return fehler(str(e))

    @app.post("/api/kurznummern/anlegen")
    def kurznummern_anlegen():
        # Vorschau neu berechnen: Was sich seit dem Anzeigen geändert hat, zählt; nur konfliktfreie Einträge
        try:
            neu = {e["e164"]: e["kurz"] for e in eintraege(muster_aus_anfrage()) if not e["fehler"]}
        except kurznummer.KurzError as e:
            return fehler(str(e))
        return jsonify(ok=True, gesetzt=quelle_fn().setzen(neu) if neu else 0)
