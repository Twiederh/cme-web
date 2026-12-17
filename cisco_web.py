"""Cisco-Telefone in der Anlage ohne CME: Gerätedaten, Telefondateien, Neustart, gesehene Geräte.

Nur mit ANLAGE=asterisk (anlage_asterisk.register). phoneapp.py kennt kein Cisco und ruft nur die Haken
`CISCO_PRUEFEN` (Prüfung beim Anlegen) und `CISCO_NEU` (nach jeder Änderung der Geräte), die hier gesetzt werden."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from flask import jsonify, request

import cisco_geraete
from phoneapp import AppError

ASYNC = True            # Neustarts der Telefone im eigenen Thread (der Test schaltet das ab)
INTERVALL = 60          # Sekunden zwischen zwei Abgleichen der Dateien


def cisco_dir() -> Path:
    return Path(os.environ.get("CISCO_DIR", "/cisco"))


def pruefen(m: dict, name: str, number: str, cisco) -> dict:
    """Prüft die Angaben `cisco` eines Geräts (Name `name` ist noch nicht in `m` oder wird ersetzt)."""
    if not isinstance(cisco, dict):
        raise AppError("Cisco-Angaben fehlen.")
    modell = str(cisco.get("modell", "")).strip()
    if modell not in cisco_geraete.MODELLE:
        raise AppError("Modell: 8845, 6901 oder ata.")
    try:
        mac = cisco_geraete.normal_mac(cisco.get("mac"))
    except ValueError as e:
        raise AppError(str(e)) from None
    neu = {"modell": modell, "mac": mac}
    if modell == "ata":
        try:
            port = int(cisco.get("port") or 1)
        except (TypeError, ValueError):
            port = 0
        if port not in (1, 2):
            raise AppError("Port: 1 oder 2.")
        neu["port"] = port
    datei = cisco_geraete.dateiname(modell, mac, neu.get("port", 1))
    for k, v in m.items():
        c = v.get("cisco")
        if c and k.lower() != name.lower() \
                and cisco_geraete.dateiname(c["modell"], c["mac"], c.get("port") or 1) == datei:
            raise AppError("Diese MAC gibt es schon.")
    neu["leitungen"] = [{"nummer": str(number)}]
    return neu


def register(app, an) -> dict:
    db = an.db
    sperre = threading.Lock()
    zustand = {"letzter_fehler": ""}

    def agent():
        f = app.config.get("SHAREDLINE_AGENT")
        return f() if f else None

    def anzeige_fn():
        namen = {str(n["number"]): n["name"] for n in an.numbers()}
        return lambda nr: namen.get(str(nr), "")

    def dateien_neu(m: dict | None = None) -> None:
        """Schreibt die Telefondateien neu (nur geänderte werden angefasst)."""
        if m is None:
            m = app.config["PHONEAPP_MOBILE"]["mobiles"]()
        ordner = cisco_dir()
        if not any(v.get("cisco") for v in m.values()) and not ordner.exists():
            return
        with sperre:
            try:
                cisco_geraete.schreiben(
                    ordner, m, anzeige_fn(),
                    {"host": os.environ.get("VM_HOST_IP", "").strip(), "tz": os.environ.get("TZ", ""),
                     "firmware": {k: None for k in cisco_geraete.MODELLE}})   # Firmware: Task 6
                zustand["letzter_fehler"] = ""
            except (OSError, KeyError, ValueError) as e:
                meldung = type(e).__name__
                if meldung != zustand["letzter_fehler"]:
                    print(f"Cisco: Telefondateien nicht geschrieben ({meldung})", flush=True)
                zustand["letzter_fehler"] = meldung

    def neustarten(namen: list[str]) -> None:
        a = agent()
        if a is None:
            return
        for n in namen:
            try:
                a.neustart(n)
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Neustart von {n} gescheitert ({type(e).__name__})", flush=True)

    def neu(m: dict, neustart=()):
        """Haken von phoneapp.mobile_save (vor dem Speichern): Nummer der Leitung angleichen, Dateien schreiben.
        Gibt die Funktion zurück, die nach dem Speichern die Telefone mit geänderter Nummer oder geändertem
        Kennwort neu starten lässt. Ein Fehler hier verhindert nie das Speichern."""
        try:
            for v in m.values():
                c = v.get("cisco")
                if c:
                    c["leitungen"] = [{"nummer": str(v["number"])}] + list(c.get("leitungen") or [])[1:]
            dateien_neu(m)
            namen = [n for n in neustart if (m.get(n) or {}).get("cisco")]
        except Exception as e:  # noqa: BLE001
            print(f"Cisco: Telefondateien nicht geschrieben ({type(e).__name__})", flush=True)
            return None
        if not namen:
            return None

        def danach() -> None:
            try:
                if ASYNC:
                    threading.Thread(target=neustarten, args=(namen,), daemon=True, name="cisco-neustart").start()
                else:
                    neustarten(namen)
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Neustart gescheitert ({type(e).__name__})", flush=True)
        return danach

    app.config["CISCO_PRUEFEN"] = pruefen
    app.config["CISCO_NEU"] = neu
    app.config["CISCO"] = {"dateien_neu": dateien_neu}

    def mobil():
        return app.config["PHONEAPP_MOBILE"]

    @app.post("/api/cisco/uebernehmen")
    def cisco_uebernehmen():
        d = request.get_json(force=True) or {}
        name = str(d.get("name", "")).strip()

        def aendern(e: dict, alle: dict) -> None:
            if e.get("art") != "telefon":
                raise AppError("Nur Tischtelefone können Cisco-Telefone sein.")
            e["cisco"] = pruefen(alle, name, e["number"], {k: d.get(k) for k in ("modell", "mac", "port")})

        key = mobil()["aendern"](name, aendern, neustart=True)
        return jsonify(ok=True, name=key)

    @app.post("/api/cisco/neustart/<name>")
    def cisco_neustart(name):
        e = next((v for k, v in mobil()["mobiles"]().items() if k.lower() == name.lower()), None)
        if e is None:
            raise AppError("Unbekanntes Gerät.")
        if not e.get("cisco"):
            raise AppError("Das ist kein Cisco-Telefon.")
        a = agent()
        gesendet = False
        if a is not None:
            try:
                gesendet = bool(a.neustart(next(k for k in mobil()["mobiles"]() if k.lower() == name.lower())))
            except Exception as ex:  # noqa: BLE001
                print(f"Cisco: Neustart von {name} gescheitert ({type(ex).__name__})", flush=True)
        return jsonify(ok=True, gesendet=gesendet)

    def angelegt() -> set[str]:
        s = set()
        for v in mobil()["mobiles"]().values():
            c = v.get("cisco")
            if c:
                s.add(c["mac"])
        return s

    def ausgeblendet() -> set[str]:
        return set(db.get("cisco", {}).get("ausgeblendet", []))

    @app.get("/api/cisco/gesehen")
    def cisco_gesehen():
        ordner = cisco_dir() / "gesehen"
        weg = angelegt() | ausgeblendet()
        aus = []
        try:
            dateien = sorted(ordner.glob("*.json"))
        except OSError:
            dateien = []
        for p in dateien:
            try:
                mac = cisco_geraete.normal_mac(p.stem)
                if mac in weg:
                    continue
                j = json.loads(p.read_text(encoding="utf-8"))
                zeit = j.get("zeit") or int(p.stat().st_mtime)
            except (ValueError, OSError):
                continue
            if not isinstance(j, dict):
                continue
            aus.append({"mac": mac, "datei": str(j.get("datei", ""))[:80], "adresse": str(j.get("adresse", ""))[:64],
                        "weg": str(j.get("weg", ""))[:16], "zeit": zeit})
        return jsonify(aus)

    @app.post("/api/cisco/gesehen/<mac>/ausblenden")
    def cisco_ausblenden(mac):
        try:
            m = cisco_geraete.normal_mac(mac)
        except ValueError as e:
            raise AppError(str(e)) from None
        with sperre:
            doc = db.get("cisco", {})
            liste = sorted(set(doc.get("ausgeblendet", [])) | {m})
            doc["ausgeblendet"] = liste
            db.put("cisco", doc)
        return jsonify(ok=True)

    def schleife() -> None:
        while True:
            time.sleep(INTERVALL)
            try:
                dateien_neu()
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Abgleich gescheitert ({type(e).__name__})", flush=True)

    def starten() -> None:
        try:
            dateien_neu()
        except Exception as e:  # noqa: BLE001
            print(f"Cisco: Start gescheitert ({type(e).__name__})", flush=True)
        threading.Thread(target=schleife, daemon=True, name="cisco-dateien").start()

    return {"dateien_neu": dateien_neu, "starten": starten}
