"""Standardmuster der internen Nummer eines Anschlusses (/api/kurznummern, nur ohne CME)."""
from __future__ import annotations

from flask import jsonify, request

import kurznummer


def register(app, db) -> None:
    @app.get("/api/kurznummern")
    def kurznummern_get():
        return jsonify(ok=True, muster=kurznummer.standard(db))

    @app.put("/api/kurznummern")
    def kurznummern_put():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            return jsonify(ok=False, error="Ungültige Anfrage."), 400
        try:
            return jsonify(ok=True, muster=kurznummer.standard_setzen(db, b.get("muster", "")))
        except kurznummer.KurzError as e:
            return jsonify(ok=False, error=str(e)), 400
