"""Phone-Button-Templates für Cisco 8845/88xx (nur ANLAGE=asterisk): Belegung der zehn Tasten neben dem Display mit
Leitungen, BLF-Tasten (Kurzwahl mit Besetztanzeige) und Kurzwahlen.

Dokument `cisco`: tasten = [{id, name, standard, tasten: [{art, number, label}, …]}], tasten_geraete = {MAC: id}. Die
Belegung rechnet cisco_geraete.tastenplan aus, den Zustand der BLF-Tasten liefert cisco_blf. Telefone übernehmen
Änderungen beim Neustart.
"""
from __future__ import annotations

import re
import threading
import uuid

from flask import jsonify, request

import cisco_geraete
import cisco_web
from cisco_web import AppError

ARTEN = ("leitung", "blf", "blf_holen", "kurzwahl", "leer")
MAX_LEITUNGEN = 5


def pruefen(tasten) -> list[dict]:
    if not isinstance(tasten, list) or not 1 <= len(tasten) <= cisco_geraete.TASTEN:
        raise AppError(f"1 bis {cisco_geraete.TASTEN} Tasten.")
    aus = []
    for i, t in enumerate(tasten, 1):
        art = str((t or {}).get("art") or "") if isinstance(t, dict) else ""
        if art not in ARTEN:
            raise AppError(f"Taste {i}: Art unbekannt.")
        if art in ("leitung", "leer"):
            aus.append({"art": art})
            continue
        nummer = re.sub(r"[\s()/-]", "", str(t.get("number") or ""))
        if not re.fullmatch(r"[0-9]{2,15}" if art.startswith("blf") else r"\+?[0-9*#]{1,32}", nummer):
            raise AppError(f"Taste {i}: " + ("Anschluss auswählen." if art.startswith("blf") else "Nummer fehlt oder ist ungültig."))
        label = " ".join(str(t.get("label") or "").split())
        if len(label) > 40:
            raise AppError(f"Taste {i}: Beschriftung höchstens 40 Zeichen.")
        aus.append({"art": art, "number": nummer, "label": label})
    while len(aus) > 1 and aus[-1]["art"] == "leer":     # leere Tasten am Ende bleiben für die Kurzwahl des Telefons
        aus.pop()
    zahl = sum(t["art"] == "leitung" for t in aus)
    if not 1 <= zahl <= MAX_LEITUNGEN:
        raise AppError(f"Ein Template braucht 1 bis {MAX_LEITUNGEN} Leitungen.")
    return aus


def umgebung(doc: dict) -> dict:
    """Für cisco_geraete: Templates, Zuordnung und Standard"""
    liste = doc.get("tasten", [])
    return {"sets": {t["id"]: t["tasten"] for t in liste}, "geraete": doc.get("tasten_geraete", {}),
            "standard": next((t["id"] for t in liste if t.get("standard")), "")}


def register(app, ctx) -> None:
    db, sperre, dateien_neu = ctx["db"], ctx["sperre"], ctx["dateien_neu"]

    def telefone() -> dict[str, dict]:
        return {n: g for n, g in sorted(ctx["mobil"]()["mobiles"]().items())
                if (g.get("cisco") or {}).get("modell") == "8845"}

    def uebersicht() -> dict:
        doc = db.get("cisco", {})
        wahl = doc.get("tasten_geraete", {})
        return {"templates": [{**t, "standard": bool(t.get("standard"))} for t in doc.get("tasten", [])],
                "geraete": [{"name": n, "nummer": str(g["number"]), "leitungen": max(1, len(g["cisco"].get("leitungen") or [])),
                             "tasten": wahl.get(g["cisco"]["mac"], "")} for n, g in telefone().items()],
                "anschluesse": ctx["anschluesse"](), "max": cisco_geraete.TASTEN}

    def eins(doc: dict, tid: str) -> dict:
        t = next((t for t in doc.get("tasten", []) if t["id"] == tid), None)
        if t is None:
            raise AppError("Dieses Template gibt es nicht mehr.")
        return t

    def name_pruefen(wert, doc: dict, tid: str = "") -> str:
        name = " ".join(str(wert or "").split())
        if not 1 <= len(name) <= 40:
            raise AppError("Name: 1 bis 40 Zeichen.")
        if any(t["name"].lower() == name.lower() and t["id"] != tid for t in doc.get("tasten", [])):
            raise AppError("Ein Template mit diesem Namen gibt es schon.")
        return name

    def blf_pruefen(tasten: list[dict]) -> list[dict]:
        da = {a["nummer"] for a in ctx["anschluesse"]()}
        for i, t in enumerate(tasten, 1):
            if t["art"].startswith("blf") and t["number"] not in da:
                raise AppError(f"Taste {i}: Den Anschluss {t['number']} gibt es nicht.")
        return tasten

    def neustart(namen) -> None:
        if namen and cisco_web.ASYNC:
            threading.Thread(target=ctx["neustarten"], args=(sorted(namen),), daemon=True, name="cisco-neustart").start()
        elif namen:
            ctx["neustarten"](sorted(namen))

    def benutzt(doc: dict) -> dict[str, str]:
        """{Gerätename: id des wirksamen Templates}"""
        return {n: cisco_geraete.softkey_wahl(umgebung(doc), g["cisco"]["mac"]) for n, g in telefone().items()}

    @app.get("/api/cisco/tasten")
    def cisco_tasten():
        return jsonify(ok=True, **uebersicht())

    @app.post("/api/cisco/tasten")
    def cisco_tasten_neu():
        """{name, vorlage: "" | id}"""
        d = request.get_json(force=True) or {}
        with sperre:
            doc = db.get("cisco", {})
            vorlage = str(d.get("vorlage") or "")
            t = {"id": uuid.uuid4().hex[:8], "name": name_pruefen(d.get("name"), doc), "standard": False,
                 "tasten": [dict(x) for x in eins(doc, vorlage)["tasten"]] if vorlage else [{"art": "leitung"}]}
            doc["tasten"] = sorted([*doc.get("tasten", []), t], key=lambda x: x["name"].lower())
            db.put("cisco", doc)
        return jsonify(ok=True, id=t["id"], **uebersicht())

    @app.put("/api/cisco/tasten/<tid>")
    def cisco_tasten_speichern(tid):
        """{name, standard, tasten, telefone: [Gerätename], neustart}"""
        d = request.get_json(force=True) or {}
        m = telefone()
        soll = [str(n) for n in d.get("telefone") or []]
        if any(n not in m for n in soll):
            raise AppError("Phone-Button-Templates gibt es nur für Cisco 88xx.")
        tasten = blf_pruefen(pruefen(d.get("tasten")))
        with sperre:
            doc = db.get("cisco", {})
            t, vorher = eins(doc, tid), benutzt(doc)
            alt = t["tasten"]
            t["name"], t["tasten"] = name_pruefen(d.get("name"), doc, tid), tasten
            t["standard"] = bool(d.get("standard"))
            if t["standard"]:
                for x in doc["tasten"]:
                    x["standard"] = x["id"] == tid
            wahl = {mac: i for mac, i in doc.get("tasten_geraete", {}).items() if i != tid}
            wahl.update({m[n]["cisco"]["mac"]: tid for n in soll})
            doc["tasten_geraete"] = wahl
            db.put("cisco", doc)
            jetzt = benutzt(doc)
            anders = [n for n in m if vorher[n] != jetzt[n] or (jetzt[n] == tid and alt != tasten)]
        dateien_neu()
        if d.get("neustart"):
            neustart(anders)
        return jsonify(ok=True, neu_gestartet=anders if d.get("neustart") else [], **uebersicht())

    @app.delete("/api/cisco/tasten/<tid>")
    def cisco_tasten_weg(tid):
        with sperre:
            doc = db.get("cisco", {})
            eins(doc, tid)
            namen = [n for n, i in benutzt(doc).items() if i == tid]
            if namen:
                raise AppError("Wird noch benutzt: " + ", ".join(namen) + ".")
            doc["tasten"] = [t for t in doc["tasten"] if t["id"] != tid]
            doc["tasten_geraete"] = {k: i for k, i in doc.get("tasten_geraete", {}).items() if i != tid}
            db.put("cisco", doc)
        return jsonify(ok=True, **uebersicht())
