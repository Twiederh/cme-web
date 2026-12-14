"""
anlage_asterisk.py - Asterisk als eigene Telefonanlage (ANLAGE=asterisk), ohne Cisco CME

Standorte, Anschlüsse und Gruppen liegen in den Tabellen von db.py. Daraus entsteht der Wählplan (waehlplan.py) als
Datei im gemeinsamen Volume mit Asterisk. Geräte verwaltet weiter phoneapp.py, Kamailio prüft ihre Anmeldung.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

from flask import abort, jsonify, request, send_file

import db
import waehlplan
from db import open_db
from halten import Halten
from phoneapp import AppError

BASE = Path(__file__).resolve().parent
TABS = ("anlage", "softphone", "users", "phonebook")
NACHHOLEN = 10          # s, so oft wird ein gescheitertes Neuladen wiederholt
RE_NUMMER = re.compile(r"[1-9][0-9]{1,4}")
RE_NOTRUF = re.compile(r"11[0-9]?")       # 110, 112 und die übrigen 11x müssen immer nach draußen gehen


class AnlageError(ValueError):
    pass


class KeineCme:
    """Steht an der Stelle des Routers. Kein Modul darf ihn in diesem Betrieb fragen."""
    def show(self, *a, **k):
        raise RuntimeError("In diesem Betrieb gibt es keine CME.")

    configure = save = show


def ami_verbindung():
    """Verbindung zu Asterisk oder None, wenn kein Kennwort gesetzt ist"""
    from voicemail import AMI
    secret = os.environ.get("VM_AMI_SECRET", "")
    return AMI(os.environ.get("VM_AMI_HOST", "asterisk"), int(os.environ.get("VM_AMI_PORT", "5038")),
               os.environ.get("VM_AMI_USER", "cmeweb"), secret) if secret else None


def ereignisse():
    """Ständige Verbindung zu Asterisk (gehaltene Gespräche)"""
    from ami import AMI
    return AMI(os.environ.get("VM_AMI_HOST", "asterisk"), int(os.environ.get("VM_AMI_PORT", "5038")),
               os.environ.get("VM_AMI_USER", "cmeweb"), os.environ.get("VM_AMI_SECRET", ""))


def _name(d: dict) -> str:
    name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip()
    if not 1 <= len(name) <= 60:
        raise AnlageError("Name: 1 bis 60 Zeichen.")
    return name


class AsteriskAnlage:
    """Treiber (anlage.Anlage). Das Ziel im Formular „Mobilgerät“ ist die Nummer des Anschlusses."""
    name = "asterisk"
    tabs = TABS

    def __init__(self, cfgdir: Path, demo: bool = False):
        self.db = open_db(cfgdir)
        self.datei = Path(cfgdir) / "extensions_anlage.conf"
        self.ami = None if demo else ami_verbindung()
        self.demo = demo
        self.lock = threading.RLock()
        self.meldung = ""                  # warum Asterisk den Stand noch nicht hat
        self.halten: Halten | None = None  # register()
        self.offen = not demo              # nach dem Start einmal neu laden: der letzte Versuch kann gescheitert sein

    # ---------- Daten ----------

    def daten(self) -> waehlplan.Daten:
        c = self.db.anlage()
        def alle(sql):
            return [dict(r) for r in c.execute(sql)]
        return waehlplan.Daten(
            standorte=alle("SELECT * FROM standort ORDER BY id"),
            anschluesse=alle("SELECT * FROM anschluss ORDER BY nummer"),
            gruppen=[{**g, "mitglieder": json.loads(g["mitglieder"])} for g in alle("SELECT * FROM gruppe ORDER BY nummer")],
            rufnummern=alle("SELECT * FROM rufnummer ORDER BY e164"),
            leitungen=[])

    def einstellungen(self) -> dict:
        return {"hinweis_ruf": self.db.get("cme-anlage", {}).get("hinweis_ruf", True) is not False}

    def geraete(self, nummer: str) -> list[dict]:
        return [{"name": k, "art": v.get("art", "app")}
                for k, v in sorted(self.db.get("cme-phoneapp-mobile", {}).items()) if v.get("number") == nummer]

    def numbers(self) -> list[dict]:
        return [{"number": a["nummer"], "name": a["name"]} for a in self.daten().anschluesse]

    def device_number(self, ziel: str) -> str:
        if not any(a["nummer"] == ziel for a in self.daten().anschluesse):
            raise AppError(f"Einen Anschluss {ziel} gibt es nicht.")
        return ziel

    prepare_device = device_number         # in Asterisk ist je Gerät nichts einzurichten

    def app_held(self, number: str, call_id: str, device: str, held: bool, dlg: dict) -> int:  # noqa: ARG002
        # Die Mitteilung kommt aus halten.py, sie braucht die Tags von Asterisk. Hier zählt nur, welches Gerät hält.
        if self.halten:
            self.halten.holder(call_id, device, held)
        return 0

    # ---------- Asterisk ----------

    def schreiben(self) -> None:
        """Wählplan schreiben. Asterisk lädt ihn nur neu, wenn er sich geändert hat oder das letzte Mal scheiterte."""
        with self.lock:
            try:
                text = waehlplan.extensions(self.daten())
                if not self.datei.exists() or self.datei.read_text() != text:
                    tmp = self.datei.with_name("." + self.datei.name + ".tmp")
                    tmp.write_text(text)
                    os.chmod(tmp, 0o644)
                    self.offen = True
                    tmp.replace(self.datei)
                if self.offen and self.ami:
                    self.ami.command("dialplan reload")
                    self.offen = False
                self.meldung = "" if not self.offen or self.ami or self.demo else "VM_AMI_SECRET ist nicht gesetzt, Asterisk lädt Änderungen nicht."
            except OSError as e:
                self.offen = True
                self.meldung = f"Asterisk hat die Änderung noch nicht übernommen ({e}). cme-web versucht es weiter."
                print(f"Anlage: {self.meldung}", flush=True)

    def nachholen(self) -> None:
        while True:
            time.sleep(NACHHOLEN)
            if self.offen and self.ami:
                try:
                    self.schreiben()
                except Exception as e:  # noqa: BLE001
                    print(f"Anlage: {type(e).__name__}: {e}", flush=True)

    # ---------- Ändern ----------

    def _frei(self, d: waehlplan.Daten, nummer: str) -> None:
        if not RE_NUMMER.fullmatch(nummer) or RE_NOTRUF.fullmatch(nummer):
            raise AnlageError("Nummer: 2 bis 5 Ziffern, nicht mit 0 am Anfang und keine Notrufnummer (11x).")
        for art, liste in (("Anschluss", d.anschluesse), ("Gruppe", d.gruppen)):
            if any(x["nummer"] == nummer for x in liste):
                raise AnlageError(f"Die Nummer {nummer} gibt es schon ({art}).")

    def _vorhanden(self, liste: list, feld: str, wert, was: str) -> dict:
        x = next((x for x in liste if x[feld] == wert), None)
        if x is None:
            raise AnlageError(f"{was} {wert} gibt es nicht.")
        return x

    @staticmethod
    def _id(key) -> int | str:
        return int(key) if re.fullmatch(r"[0-9]{1,9}", str(key)) else str(key)

    def speichern(self, art: str, key: str, b: dict) -> dict:
        with self.lock:
            d, c, neu = self.daten(), self.db.anlage(), b.get("neu") is True
            if art == "standort":
                werte = {"name": _name(b), "vorwahl": str(b.get("vorwahl") or "").strip().removeprefix("0")}
                if not re.fullmatch(r"([1-9][0-9]{1,4})?", werte["vorwahl"]):
                    raise AnlageError("Vorwahl: nur Ziffern, zum Beispiel 06187.")
                if key == "neu":
                    cur = c.execute("INSERT INTO standort (name, vorwahl) VALUES (:name, :vorwahl)", werte)
                    return {"id": cur.lastrowid}
                self._vorhanden(d.standorte, "id", self._id(key), "Den Standort")
                c.execute("UPDATE standort SET name = :name, vorwahl = :vorwahl WHERE id = :id",
                          {**werte, "id": self._id(key)})
            elif art == "anschluss":
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.anschluesse, "nummer", key, "Den Anschluss")
                abgehend = str(b.get("abgehend") or "").strip() or None
                if abgehend and not any(r["e164"] == abgehend for r in d.rufnummern):
                    raise AnlageError(f"Die Rufnummer {abgehend} gibt es nicht.")
                name = _name(b)
                standort = self._vorhanden(d.standorte, "id", self._id(b.get("standort")), "Den Standort")["id"]
                c.execute("INSERT INTO anschluss (nummer, name, standort, abgehend) VALUES (?, ?, ?, ?) "
                          "ON CONFLICT (nummer) DO UPDATE SET name = excluded.name, standort = excluded.standort, "
                          "abgehend = excluded.abgehend", (key, name, standort, abgehend))
            else:
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.gruppen, "nummer", key, "Die Gruppe")
                wer = b.get("mitglieder")
                wer = [str(m) for m in wer] if isinstance(wer, list) else []
                if not wer:
                    raise AnlageError("Mindestens ein Mitglied auswählen.")
                if len(set(wer)) != len(wer):
                    raise AnlageError("Ein Mitglied ist doppelt.")
                for m in wer:
                    self._vorhanden(d.anschluesse, "nummer", m, "Den Anschluss")
                sek = str(b.get("sekunden", 30))
                if not re.fullmatch(r"[0-9]{1,3}", sek) or not 5 <= int(sek) <= 120:
                    raise AnlageError("Klingeldauer: 5 bis 120 Sekunden.")
                c.execute("INSERT INTO gruppe (nummer, name, mitglieder, sekunden) VALUES (?, ?, ?, ?) "
                          "ON CONFLICT (nummer) DO UPDATE SET name = excluded.name, mitglieder = excluded.mitglieder, "
                          "sekunden = excluded.sekunden", (key, _name(b), json.dumps(wer), int(sek)))
            return {}

    def loeschen(self, art: str, key: str) -> None:
        with self.lock:
            d, c = self.daten(), self.db.anlage()
            if art == "standort":
                s = self._vorhanden(d.standorte, "id", self._id(key), "Den Standort")
                stoert = [f"Anschluss {a['nummer']}" for a in d.anschluesse if a["standort"] == s["id"]]
                if not stoert and len(d.standorte) == 1:
                    raise AnlageError("Der letzte Standort bleibt.")
                sql, wert = "DELETE FROM standort WHERE id = ?", s["id"]
            else:
                liste, was = (d.anschluesse, "Den Anschluss") if art == "anschluss" else (d.gruppen, "Die Gruppe")
                self._vorhanden(liste, "nummer", key, was)
                stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == key]
                if art == "anschluss":
                    stoert = ([f"Gerät {g['name']}" for g in self.geraete(key)]
                              + [f"Gruppe {g['nummer']}" for g in d.gruppen if key in g["mitglieder"]] + stoert)
                sql, wert = f"DELETE FROM {art} WHERE nummer = ?", key
            if stoert:
                raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
            c.execute(sql, (wert,))


def register(app, router, demo: bool, cfgdir: Path) -> None:
    """Ersetzt im Betrieb ohne CME den größten Teil von cme_web.create_app"""
    import acme
    import anlage
    import phoneapp
    import phonebook
    import portal
    import sharedline

    an = app.config["ANLAGE"] = anlage.create(app, router, cfgdir, demo)

    def nicht(*_a, **_k):
        raise RuntimeError("In diesem Betrieb gibt es keine CME.")
    phonebook.register(app, router, nicht, demo, cfgdir, os.environ.get("VM_HOST_IP", ""))
    portal.register(app, router, demo, cfgdir)
    phoneapp.register(app, router, demo, cfgdir)
    acme.register(app, demo, cfgdir, Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")))
    sharedline.register(app, router, demo, cfgdir)

    @app.errorhandler(404)
    def nicht_da(_e):
        return jsonify(ok=False, error="Nicht gefunden."), 404

    @app.errorhandler(AnlageError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/anlage.js")
    def anlage_js():
        return send_file(BASE / "static" / "anlage.js", mimetype="text/javascript", max_age=0)

    @app.get("/")
    def index():
        # eigene Startseite, nur Kopf und Stile aus der Oberfläche der CME
        kopf = (BASE / "static" / "index.html").read_text(encoding="utf-8").split("</head>", 1)[0]
        return (kopf.replace("<title>CME Telefonanlage</title>", "<title>Telefonanlage</title>") + "</head>\n"
                + (BASE / "static" / "anlage.html").read_text(encoding="utf-8")), 200, {
            "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}

    @app.get("/api/anlage")
    def anlage_get():
        d = an.daten()
        return jsonify(ok=True, standorte=d.standorte, gruppen=d.gruppen, rufnummern=d.rufnummern,
                       leitungen=d.leitungen, einstellungen=an.einstellungen(), meldung=" ".join([an.meldung, *db.problems()]).strip(),
                       anschluesse=[{**a, "geraete": an.geraete(a["nummer"])} for a in d.anschluesse])

    def geaendert(**mehr):
        an.schreiben()
        return jsonify(ok=True, warnung=an.meldung, **mehr)

    ARTEN = ("standort", "anschluss", "gruppe")

    @app.put("/api/anlage/einstellungen")
    def anlage_einstellungen():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict) or not isinstance(b.get("hinweis_ruf"), bool):
            raise AnlageError("Ungültige Anfrage.")
        an.db.put("cme-anlage", {"hinweis_ruf": b["hinweis_ruf"]})
        return jsonify(ok=True)

    @app.put("/api/anlage/<art>/<key>")
    def anlage_put(art, key):
        if art not in ARTEN:
            abort(404)
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise AnlageError("Ungültige Anfrage.")
        try:
            return geaendert(**an.speichern(art, key, b))
        except sqlite3.IntegrityError:
            raise AnlageError("Die Angaben passen nicht zusammen, bitte die Seite neu laden.") from None

    @app.delete("/api/anlage/<art>/<key>")
    def anlage_delete(art, key):
        if art not in ARTEN:
            abort(404)
        an.loeschen(art, key)
        return geaendert()

    an.schreiben()
    if an.ami:
        an.halten = Halten(ereignisse(), app.config["PHONEAPP_MOBILE"]["notify_held"], os.environ.get("SIP_DOMAIN", "").strip(),
                           os.environ.get("VM_HOST_IP", "").strip(),
                           klingeln=lambda: an.einstellungen()["hinweis_ruf"])
        an.halten.start()
    if not demo:
        threading.Thread(target=an.nachholen, daemon=True, name="anlage").start()
