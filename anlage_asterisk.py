"""
anlage_asterisk.py - Asterisk als eigene Telefonanlage (ANLAGE=asterisk), ohne Cisco CME

Standorte, Anschlüsse, Gruppen, Leitungen und Rufnummern liegen in den Tabellen von db.py. Daraus entstehen Wählplan und
Leitungen (waehlplan.py) als Dateien im gemeinsamen Volume mit Asterisk. Geräte verwaltet weiter phoneapp.py, Kamailio prüft ihre Anmeldung.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from flask import abort, jsonify, redirect, request, send_file

import cisco_dialog
import db
import konferenz
import kurznummer
import kurznummer_web
import menue
import modul
import praesenz_ami
import traefik_dyn
import waehlplan
from db import open_db
from geheim import Geheim
from halten import Halten
from lampe import Lampe
from nachrichten import list_messages
from phoneapp import AppError

BASE = Path(__file__).resolve().parent
TABS = ("anlage", "softphone", "users", "phonebook", "recording", "fax", "jitsi")
NACHHOLEN = 10          # s, so oft wird ein gescheitertes Neuladen wiederholt
AUFLOESEN = 600         # s, so oft werden die Adressen der Leitungen ohne Anmeldung neu aufgelöst (Datei leitungen)
TLS_OHNE_ANMELDUNG = "Leitung über TLS nur mit Anmeldung: ohne Anmeldung erreicht der Anbieter die Anlage nicht."
RE_NUMMER = re.compile(r"[1-9][0-9]{1,4}")
RE_NOTRUF = re.compile(r"11[0-9]?")       # 110, 112 und die übrigen 11x müssen immer nach draußen gehen


RE_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
RE_E164 = re.compile(r"\+[1-9][0-9]{6,14}")
RE_ANMELDUNG = re.compile(r"^\s*leitung-(\d+)/.*\s(Registered|Unregistered|Rejected|Stopped)\b(?:\s*\(exp\. (\d+)s( ago)?\))?", re.M)
RE_CONTACT = re.compile(r"^\s*Contact:\s+leitung-(\d+)/.*\s(Avail|Unavail|NonQual|Unknown|Created|Removed)\b", re.M)
RE_PIN = re.compile(r"[0-9]{4,10}")
RE_EMAIL = re.compile(r"[A-Za-z0-9_+][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
RE_MINUTEN = re.compile(r"/minuten/(\d+)/(\d{8})\s*:\s*(\d+)")
# Postfächer vor dem Wählplan, der dorthin verweist
NEULADEN = {"mailboxes.conf": "module reload app_voicemail.so", "confbridge_anlage.conf": "module reload app_confbridge.so", "extensions_anlage.conf": "dialplan reload", "pjsip_anlage.conf": "module reload res_pjsip.so"}

_PROVIDER = {"port": 5060, "transport": "udp", "anmelden": 1, "format": "e164", "gerufen": "to", "absender": "pai",
             "ausland": 0, "minuten": 120, "gleichzeitig": 2, "benutzer": "", "t38": 0}
LEITUNG_ARTEN = {      # Vorgaben je Art, alles änderbar
    "provider": _PROVIDER,
    "sip": _PROVIDER,
    "fritzbox": {**_PROVIDER, "format": "national", "gerufen": "fest", "absender": "konto"},
    "trunk": {**_PROVIDER, "anmelden": 0, "gerufen": "ruri", "absender": "from"},
}
LEITUNG_WAHL = {       # Feld -> (erlaubte Werte, Meldung)
    "transport": (("udp", "tcp", "tls"), "Transport: udp, tcp oder tls."),
    "format": (("e164", "ohneplus", "national"), "Format: e164, ohneplus oder national."),
    "gerufen": (("ruri", "to", "fest"), "Gerufene Rufnummer: ruri, to oder fest."),
    "absender": (("from", "pai", "konto"), "Absender: from, pai oder konto."),
}
LEITUNG_ZAHL = {       # Feld -> (kleinster, größter Wert, Name)
    "port": (1, 65535, "Port"), "minuten": (1, 1440, "Minuten je Tag"), "gleichzeitig": (1, 50, "Gleichzeitige Gespräche"),
}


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


def leitungen_kaputt(d: waehlplan.Daten, zustand: dict) -> dict:
    """Leitung -> warum sie nicht geht"""
    kaputt = {}
    for l in d.leitungen:
        i = l["id"]
        if not l["kennwort_lesbar"]:
            kaputt[i] = "Das gespeicherte Kennwort ist nicht mehr lesbar. Bitte das Kennwort neu eingeben."
        elif zustand.get(i) == "abgelehnt":
            kaputt[i] = "abgelehnt. Die Gegenstelle nimmt die Anmeldung nicht an, bitte Benutzername und Kennwort prüfen."
        elif zustand.get(i) == "nicht erreichbar":
            kaputt[i] = "nicht erreichbar. Bitte Server, Port und Transport prüfen." + (
                " Eine TK-Anlage muss diese Anlage außerdem als Gegenstelle eintragen (bei der Cisco CME: Dial-Peer mit"
                " session target auf diese Anlage, Port 5080, oder ip address trusted list), sonst antwortet sie nicht." if l.get("art") == "trunk" else
                " Steht diese Anlage nicht im Heimnetz der Fritz!Box, verwirft die Fritz!Box die Anmeldung ohne Antwort: Dann beim"
                " Telefoniegerät in der Fritz!Box „Anmeldung aus dem Internet erlauben“ einschalten (verlangt ein sicheres Kennwort)."
                if l.get("art") == "fritzbox" else "")
    return kaputt


def notruf_pruefung(d: waehlplan.Daten, zustand: dict) -> list[tuple[str, str]]:
    """(Stufe bad|warn, Text) je Standort, dessen Notrufleitung fehlt, nicht geht oder unbekannt ist"""
    kaputt, out = leitungen_kaputt(d, zustand), []
    for s in d.standorte:
        i = s["notruf_leitung"]
        name = next((l["name"] for l in d.leitungen if l["id"] == i), "")
        if i is None:
            out.append(("bad", f"Standort {s['name']}: keine Notrufleitung gewählt. 110 und 112 gehen über irgendeine Leitung und können "
                               "bei der falschen Leitstelle ankommen."))
        elif i in kaputt:
            out.append(("bad", f"Standort {s['name']}: Die Notrufleitung {name} geht nicht. 110 und 112 gehen über eine andere Leitung, "
                               "falls es eine gibt."))
        elif not zustand.get(i):
            out.append(("warn", f"Standort {s['name']}: Der Zustand der Notrufleitung {name} ist unbekannt."))
    return out


def aufloesen(host: str) -> list[str]:
    """IPv4-Adressen eines Namens (A-Einträge); OSError, wenn es keine gibt"""
    adressen = sorted({a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)})
    if not adressen:
        raise OSError(f"{host}: keine IPv4-Adresse")
    return adressen


def hinweise(d: waehlplan.Daten, zustand: dict, verbraucht: dict, unaufloesbar=frozenset()) -> list[dict]:
    """Was an Leitungen und Notruf nicht stimmt (bad, warn) oder zu wissen ist (info), Wichtiges zuerst.
    unaufloesbar: Namen von Leitungen ohne Anmeldung, die sich zuletzt nicht auflösen ließen."""
    out = []
    def melde(stufe, text):
        out.append({"stufe": stufe, "text": text})
    kaputt = leitungen_kaputt(d, zustand)
    for l in d.leitungen:
        i, name = l["id"], l["name"]
        if i in kaputt:
            melde("bad", f"Leitung {name}: {kaputt[i]}")
        if verbraucht.get(i, 0) >= l["minuten"] * 60:
            melde("warn", f"Leitung {name}: Die {l['minuten']} Minuten für heute sind verbraucht. Anrufe nach draußen gehen erst "
                          "morgen wieder, Notrufe weiterhin.")
        if l["gerufen"] == "fest" and not any(r["leitung"] == i for r in d.rufnummern):
            melde("warn", f"Leitung {name}: noch keine Rufnummer angelegt, Anrufe von draußen kommen nicht an.")
        if not waehlplan.erzeugt(d, l):
            if waehlplan.am_proxy(d, l):
                melde("bad", f"Leitung {name}: am Standort mit Proxy nur mit Anmeldung über UDP/TCP.")
            else:
                melde("bad", f"Leitung {name}: über TLS nur mit Anmeldung, ohne Anmeldung erreicht der Anbieter die Anlage nicht.")
            continue
        if not l["anmelden"] and l.get("host") in unaufloesbar:
            melde("warn", f"Leitung {name}: {l['host']} lässt sich nicht auflösen. Anrufe von draußen kommen nur von den "
                          "zuletzt bekannten Adressen an.")
        if l["transport"] != "tls":
            melde("info", f"Leitung {name}: unverschlüsselt ({l['transport'].upper()}).")
        if l["ausland"]:
            melde("info", f"Leitung {name}: Ausland, 0900 und 118xx sind freigegeben.")
    if not d.leitungen:
        melde("bad", "Es gibt keine Leitung nach draußen, auch 110 und 112 sind nicht erreichbar.")
    else:
        for stufe, text in notruf_pruefung(d, zustand):
            melde(stufe, text)
        ohne = [f"{a['nummer']} {a['name']}" for a in d.anschluesse if not a["abgehend"]]
        if ohne:
            melde("info", f"Ohne abgehende Nummer, nach draußen geht nur der Notruf: {', '.join(ohne)}.")
    return sorted(out, key=lambda h: ("bad", "warn", "info").index(h["stufe"]))


class AsteriskAnlage:
    """Treiber (anlage.Anlage). Das Ziel im Formular „Mobilgerät“ ist die Nummer des Anschlusses."""
    name = "asterisk"
    tabs = TABS

    def __init__(self, cfgdir: Path, demo: bool = False):
        self.db = open_db(cfgdir)
        self.dir = Path(cfgdir)
        self.geheim = Geheim(Path(os.environ.get("ANLAGE_KEY_FILE", "").strip() or self.dir / "anlage.key"))
        self.spool = Path(os.environ.get("VM_SPOOL_DIR", "").strip() or "/data/voicemail")
        self.host_ip = os.environ.get("VM_HOST_IP", "").strip()
        # SDP der Leitungen über Kamailio: Adresse der veröffentlichten RTP-Ports (Testanlage: Asterisk selbst)
        self.medien_ip = os.environ.get("LEITUNG_MEDIEN_IP", "").strip() or self.host_ip
        self.datadir = Path(os.environ.get("PHONEAPP_DATA_DIR", "").strip() or "/data/push")
        self.leitung_adressen: dict[str, list[str]] = {}   # Name -> zuletzt aufgelöste Adressen (Datei leitungen)
        self.unaufloesbar: set[str] = set()                 # Namen, die sich zuletzt nicht auflösen ließen
        self.aufgeloest = 0.0                               # time.monotonic() der letzten Auflösung
        self.leitungen_lock = threading.Lock()
        self.sounds = self.dir / "sounds"   # Ansagen der Menüs, für Asterisk /etc/asterisk/cme/sounds
        self.sprache = menue.Sprache(self.dir / "tts-voices")
        self.ami = None if demo else ami_verbindung()
        self.demo = demo
        self.abgelehnt: dict[int, float] = {}   # Leitung -> zuletzt als abgelehnt erkannt (time.monotonic), für zustand()
        self.lock = threading.RLock()
        self.meldung = ""                  # warum Asterisk den Stand noch nicht hat
        self.halten: Halten | None = None  # register()
        self.lampe: Lampe | None = None    # register()
        self.aufnahmen = None              # register(): aufnahme.Aufnahmen
        # Dateien, die Asterisk noch laden muss. Nach dem Start alle: der letzte Versuch kann gescheitert sein
        self.offen = set() if demo else set(NEULADEN)

    # ---------- Daten ----------

    def daten(self, klartext: bool = False) -> waehlplan.Daten:
        """klartext: Leitungen mit Kennwort, nur für die Datei an Asterisk; unlesbare fehlen dann. Sonst steht statt des
        Kennworts nur da, ob es gesetzt und lesbar ist."""
        c = self.db.anlage()
        def alle(sql):
            return [dict(r) for r in c.execute(sql)]
        leitungen = []
        for l in alle("SELECT * FROM leitung ORDER BY id"):
            blob = l.pop("kennwort")
            pw = self.geheim.auf(blob) if blob else None
            lesbar = not blob or pw is not None
            if not klartext:
                leitungen.append({**l, "kennwort_gesetzt": bool(blob), "kennwort_lesbar": lesbar})
            elif lesbar:
                leitungen.append({**l, "kennwort": pw})
        d = waehlplan.Daten(
            # token_hash und kopplung_hash bleiben in der Datenbank (standort_proxy.py)
            standorte=alle("SELECT id, name, vorwahl, notruf_leitung, proxy, wg_ip, wg_pub, gekoppelt, zuletzt, kopplung_bis, "
                           "proxy_adresse FROM standort ORDER BY id"),
            anschluesse=alle("SELECT * FROM anschluss ORDER BY nummer"),
            gruppen=[{**g, "mitglieder": json.loads(g["mitglieder"])} for g in alle("SELECT * FROM gruppe ORDER BY nummer")],
            rufnummern=alle("SELECT * FROM rufnummer ORDER BY e164"),
            leitungen=leitungen,
            postfaecher=alle("SELECT * FROM postfach ORDER BY nummer"),
            faxe=alle("SELECT * FROM fax ORDER BY nummer"),
            ki=(ki := self.db.get("ki-empfang", {})).get("an") is True,
            ki_rueckfall=next((str(p.get("anschluss")) for p in ki.get("personen") or []
                               if isinstance(p, dict) and p.get("name") == ki.get("rueckfall_person")), ""))
        namen = waehlplan.namen(d)
        raeume = [{**json.loads(z["inhalt"]), "id": z["id"], "name": z["name"], "number": z["nummer"]}
                  for z in alle("SELECT * FROM konferenz ORDER BY id")]
        return dataclasses.replace(d, konferenzen=raeume, aufnahme=self.aufnahme_daten(), jitsi=self.jitsi_raeume(),
                                   menues=[self._menue_zeile(m, namen) for m in alle("SELECT * FROM menue ORDER BY id")])

    def jitsi_raeume(self) -> list[dict]:
        """Jitsi-Räume mit Nummer aus dem Dokument cme-jitsi (Tab Jitsi), jid = Raum@MUC"""
        import jitsi
        s = self.db.get("cme-jitsi", {})
        s = s if isinstance(s, dict) else {}
        muc = str(s.get("muc") or "")
        return [{"number": str(x["number"]), "jid": jitsi.room_jid(str(x.get("room") or ""), muc), "name": str(x.get("name") or ""),
                 "room": str(x.get("room") or "")}
                for x in s.get("rooms") or [] if isinstance(x, dict) and x.get("number") and x.get("room")]

    def aufnahme_daten(self) -> dict:
        """Einstellungen der Aufzeichnung für den Wählplan (Dokument cme-recording, ohne CME standardmäßig aus)"""
        s = self.db.get("cme-recording", {})
        s = s if isinstance(s, dict) else {}
        ids = []
        for x in s.get("leitungen") or []:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
        return {"enabled": bool(s.get("enabled", False)), "mode": "demand" if s.get("mode") == "demand" else "always",
                "notice": bool(s.get("notice", True)), "leitungen": ids, "ansage": (self.sounds / "rec-notice.wav").exists()}

    def ansage_fuer_raum(self) -> None:
        """Ein Raum soll aufzeichnen, die Ansage „wird aufgezeichnet“ ist an, ihre Datei fehlt aber: Standardtext vorlesen.
        Sonst gingen die Teilnehmer ohne Hinweis in den aufgezeichneten Raum. Geht das nicht, wird nicht gespeichert."""
        a = self.aufnahme_daten()
        if not (a["enabled"] and a["mode"] == "always" and a["notice"]) or a["ansage"] or not self.aufnahmen:
            return
        import recording
        tts = self.db.get("cme-recording", {}).get("notice_tts")
        tts = tts if isinstance(tts, dict) else {}
        try:
            self.aufnahmen.notice(recording.DEFAULT_NOTICE, tts.get("voice"), tts.get("speed"))
        except Exception as e:  # noqa: BLE001 – Piper und ffmpeg
            raise AnlageError(f"Die Ansage „wird aufgezeichnet“ fehlt und lässt sich nicht erzeugen ({e}). "
                              "Ansage im Tab Aufzeichnung anlegen oder ausschalten.") from None

    def ansage_datei(self, mid: int) -> Path:
        """Mit CME heißen die Ansagen im selben Ordner ivr-<id>.wav (vmapps), deshalb ein eigener Name"""
        return self.sounds / f"menue-{mid}.wav"

    def satz_dateien(self, mid: int) -> list[str]:
        """Vorhandene Sätze der Spracherkennung eines Menüs (Dateinamen ohne Endung)"""
        return sorted(p.stem for p in self.sounds.glob(f"menue-{mid}-*.wav"))

    def _menue_zeile(self, z: dict, namen: dict[str, str]) -> dict:
        """Menü wie mit CME, dazu ansage (WAV vorhanden), ansage_veraltet (sie gehört zu einem anderen Text, oder ein Satz
        der Spracherkennung fehlt oder ist veraltet). Nur intern: erzeugt (tts, aus dem die WAV entstand), erzeugt_saetze
        (Datei -> menue.satz_stempel), satz_dateien (vorhandene Sätze)."""
        m = {**json.loads(z["inhalt"]), "id": z["id"], "name": z["name"], "number": z["nummer"]}
        m["ansage"] = self.ansage_datei(z["id"]).exists()
        m["satz_dateien"] = self.satz_dateien(z["id"])
        m["ansage_veraltet"] = bool(m["ansage"] and m.get("erzeugt") != m.get("tts")
                                    or menue.saetze_offen("menue", m, namen, set(m["satz_dateien"]).__contains__))
        return m

    @staticmethod
    def menue_nutzer(d: waehlplan.Daten, ziel: str, arten=("dial", "voicemail")) -> list[str]:
        """Menüs, die zu dieser Nummer durchstellen oder auf ihr Postfach zeigen"""
        return [f"Menü {m['name']}" for m in d.menues
                if any(a.get("action") in arten and a.get("target") == ziel
                       for a in [*m["keys"].values(), m.get("on_timeout") or {}, m.get("on_invalid") or {}])]

    def postfaecher(self, d: waehlplan.Daten) -> list[dict]:
        """Für die Oberfläche: ohne PIN, mit Zahl der Nachrichten"""
        out = []
        for p in d.postfaecher:
            neu, alt = self.nachrichtenstand([p["nummer"]])
            out.append({"nummer": p["nummer"], "eingeschaltet": bool(p["eingeschaltet"]), "sekunden": p["sekunden"],
                        "email": p["email"], "neu": neu, "alt": alt})
        return out

    def verbraucht(self) -> dict[int, int]:
        """Leitung -> heute abgehend vertelefonierte Sekunden, beendete Gespräche"""
        try:
            text = self.ami.command("database show minuten") if self.ami else ""
        except OSError:
            return {}
        return {int(m[1]): int(m[3]) for m in RE_MINUTEN.finditer(text) if m[2] == time.strftime("%Y%m%d")}

    def stand_melden(self) -> None:
        """Asterisk sagen, welche Leitungen nicht gehen: Der Notruf versucht sie zuletzt (Kontext notruf)"""
        if not self.halten or not (leitungen := self.daten().leitungen):
            return
        ami = self.halten.ami
        stand = self.zustand(leitungen, lambda b: ami.action("Command", Command=b).get("Output", ""))
        for i, z in stand.items():
            if z and z != "meldet sich an":
                ami.dbput("leitung-weg", str(i), "1" if z in ("nicht erreichbar", "abgelehnt") else "0")

    def zustand(self, leitungen: list, befehl=None) -> dict[int, str]:
        """Leitung -> angemeldet, meldet sich an, abgelehnt, nicht erreichbar, ohne Anmeldung oder "" (unbekannt)"""
        if not leitungen or not self.ami:
            return {}
        befehl = befehl or self.ami.command
        try:
            an = {int(m[1]): m for m in RE_ANMELDUNG.finditer(befehl("pjsip show registrations"))}
            da = {int(m[1]): m[2] for m in RE_CONTACT.finditer(befehl("pjsip show contacts"))}
        except OSError:
            return {}
        out = {}
        for l in leitungen:
            i = l["id"]
            if not l["anmelden"]:
                out[i] = {"Avail": "ohne Anmeldung", "Unavail": "nicht erreichbar"}.get(da.get(i), "")      # sonst: noch nicht geprüft
            elif i in an:
                # „Rejected“ zeigt Asterisk auch, wenn niemand antwortet. Nur nach einer echten Ablehnung wartet es
                # länger als ohne Antwort (waehlplan.pausen); kurz vor dem nächsten Versuch bleibt es bei der letzten Ablehnung
                # (gemerkt bis zum Ergebnis des nächsten Versuchs; zustand() läuft alle 10 s).
                _, status, rest, vorbei = an[i].groups()
                warten = 0 if vorbei else int(rest or 0)
                if status == "Rejected" and warten > waehlplan.pausen(l)[0]:
                    self.abgelehnt[i] = time.monotonic()
                elif status != "Rejected":
                    self.abgelehnt.pop(i, None)
                out[i] = ("angemeldet" if status == "Registered" else
                          "abgelehnt" if status == "Stopped" or (status == "Rejected" and
                                                                 time.monotonic() - self.abgelehnt.get(i, -1e9) < waehlplan.pausen(l)[0] + 15)
                          # Nach Start und Änderung wartet Asterisk kurz mit dem ersten Versuch. Das ist kein Ausfall.
                          else "meldet sich an" if status == "Unregistered" and (not vorbei or int(rest) <= 4)
                          else "nicht erreichbar")
        return out

    def einstellungen(self) -> dict:
        return {"hinweis_ruf": self.db.get("cme-anlage", {}).get("hinweis_ruf", True) is not False}

    def geraete(self, nummer: str) -> list[dict]:
        return [{"name": k, "art": v.get("art", "app"),
                 **({"cisco": {x: v["cisco"][x] for x in ("modell", "mac", "port") if x in v["cisco"]}} if v.get("cisco") else {})}
                for k, v in sorted(self.db.get("cme-phoneapp-mobile", {}).items()) if v.get("number") == nummer]

    def telefone(self) -> dict[str, str]:
        """Tischtelefon -> Nummer"""
        return {k: v.get("number", "") for k, v in self.db.get("cme-phoneapp-mobile", {}).items() if v.get("art") == "telefon"}

    def nachrichtenstand(self, nummern: list[str]) -> tuple[int, int]:
        """(neue, alte) in diesen Postfächern zusammen"""
        ordner = [m["folder"] for nr in nummern for m in list_messages(self.spool, nr)]
        return ordner.count("INBOX"), ordner.count("Old")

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
        """Dateien für Asterisk schreiben. Es lädt nur neu, was sich geändert hat oder das letzte Mal scheiterte."""
        with self.lock:
            try:
                # ausgeschaltete Module: ihre Daten bleiben, gehen aber nicht in den Wählplan (Leitungen betrifft das nicht)
                d = modul.fuer_waehlplan(self.daten(), modul.aus(self.db))
                for name, text, rechte in (
                        ("pjsip_anlage.conf", waehlplan.pjsip(self.daten(klartext=True), self.host_ip, self.medien_ip), 0o640),
                        ("mailboxes.conf", waehlplan.mailboxes(d), 0o640),
                        ("confbridge_anlage.conf", waehlplan.confbridge(d), 0o644),
                        ("extensions_anlage.conf", waehlplan.extensions(d), 0o644)):
                    datei = self.dir / name
                    if datei.exists() and datei.read_text(encoding="utf-8") == text:
                        continue
                    tmp = self.dir / f".{name}.tmp"
                    tmp.unlink(missing_ok=True)
                    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte), "w", encoding="utf-8") as f:
                        f.write(text)
                    self.offen.add(name)
                    tmp.replace(datei)
                if self.ami:
                    for name in NEULADEN:
                        if name in self.offen:
                            self.ami.command(NEULADEN[name])
                            self.offen.discard(name)
                self.meldung = "" if not self.offen or self.ami or self.demo else "VM_AMI_SECRET ist nicht gesetzt, Asterisk lädt Änderungen nicht."
            except OSError as e:
                self.offen = self.offen or {"extensions_anlage.conf"}      # damit nachholen() es wieder versucht
                self.meldung = f"Asterisk hat die Änderung noch nicht übernommen ({e}). cme-web versucht es weiter."
                print(f"Anlage: {self.meldung}", flush=True)
        self.leitungen_schreiben()

    def leitungen_schreiben(self) -> None:
        """Datei leitungen für Kamailio (htable lip): "<ip> <leitung>" je Adresse einer Leitung ohne Anmeldung.
        Kamailio nimmt Anrufe ohne line-Parameter nur von dort an. Lässt sich ein Name nicht auflösen, bleiben seine
        zuletzt bekannten Adressen (Hinweis „warn“). Außerhalb von self.lock: das Auflösen kann dauern."""
        if self.demo:
            return
        with self.leitungen_lock:
            self.aufgeloest = time.monotonic()
            fehlt, neu = set(), {}

            def adressen(host: str) -> list[str]:
                try:
                    a = [x for x in aufloesen(host) if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){3}", x)]
                    if not a:
                        raise OSError("keine IPv4-Adresse")
                except OSError as e:
                    if host not in self.unaufloesbar:
                        print(f"Anlage: Leitung {host} nicht auflösbar ({e}), alte Adressen bleiben", flush=True)
                    fehlt.add(host)
                    a = self.leitung_adressen.get(host, [])
                neu[host] = a
                return a
            try:
                zeilen = waehlplan.leitungen_ohne_anmeldung(self.daten(), adressen)
            except sqlite3.Error as e:
                print(f"Anlage: Leitungen nicht gelesen ({e})", flush=True)
                return
            self.leitung_adressen, self.unaufloesbar = neu, fehlt
            import standort_proxy
            try:
                standort_proxy._schreiben(self.datadir / "leitungen", "".join(f"{ip} {i}\n" for ip, i in zeilen), 0o644)
            except OSError as e:
                print(f"Anlage: Datei leitungen nicht beschreibbar ({e})", flush=True)

    def anmelden(self, key: str) -> None:
        """Leitung nach geändertem Zugang gleich neu anmelden; sie ist dabei kurz nicht erreichbar. Ein neues Kennwort benutzt Asterisk sonst erst beim nächsten Auffrischen,
        und ein falsches fiele bis dahin nicht auf."""
        l = next((l for l in self.daten().leitungen if str(l["id"]) == key), None)
        if not self.ami or self.offen or not l or not l["anmelden"] or not l["kennwort_lesbar"]:
            return
        try:
            self.ami.command(f"pjsip send register leitung-{l['id']}")
        except OSError as e:
            print(f"Anlage: Leitung {key} nicht neu angemeldet ({e})", flush=True)

    def nachholen(self) -> None:
        while True:
            time.sleep(NACHHOLEN)
            try:
                if self.offen and self.ami:
                    self.schreiben()
                elif time.monotonic() - self.aufgeloest >= AUFLOESEN:
                    self.leitungen_schreiben()
                self.stand_melden()
            except Exception as e:  # noqa: BLE001
                print(f"Anlage: {type(e).__name__}: {e}", flush=True)

    # ---------- Ändern ----------

    def _frei(self, d: waehlplan.Daten, nummer: str) -> None:
        if not RE_NUMMER.fullmatch(nummer) or RE_NOTRUF.fullmatch(nummer):
            raise AnlageError("Nummer: 2 bis 5 Ziffern, nicht mit 0 am Anfang und keine Notrufnummer (11x).")
        for art, liste in (("Anschluss", d.anschluesse), ("Gruppe", d.gruppen),
                           ("Menü", [{"nummer": m["number"]} for m in d.menues]),
                           ("Konferenzraum", [{"nummer": r["number"]} for r in d.konferenzen]), ("Fax", d.faxe),
                           ("Jitsi-Raum", [{"nummer": j["number"]} for j in d.jitsi])):
            if any(x["nummer"] == nummer for x in liste):
                raise AnlageError(f"Die Nummer {nummer} gibt es schon ({art}).")
        r = next((r for r in d.rufnummern if r.get("kurz") == nummer), None)
        if r:
            raise AnlageError(f"Die Nummer {nummer} gibt es schon (Kurznummer von {r['e164']}).")

    def kurz_setzen(self, neu: dict[str, str]) -> int:
        """Kurznummern mehrerer Rufnummern auf einmal (kurznummer_web „anlegen“). Unter der Sperre noch einmal geprüft:
        Rufnummern, die es nicht mehr gibt oder die inzwischen eine Kurznummer haben, und belegte Nummern fallen weg."""
        with self.lock:
            d, c = self.daten(), self.db.anlage()
            belegt, ohne = self.kurz_belegt(d, ohne_e164=""), {r["e164"] for r in d.rufnummern if not r.get("kurz")}
            werte = []
            for e164, kurz in neu.items():
                try:
                    kurznummer.frei(kurznummer.pruefen(kurz), belegt)
                except kurznummer.KurzError:
                    continue
                if e164 in ohne:
                    werte.append((kurz, e164))
                    belegt[kurz] = f"Kurznummer von {e164}"
            c.execute("BEGIN IMMEDIATE")
            try:
                c.executemany("UPDATE rufnummer SET kurz = ? WHERE e164 = ? AND kurz IS NULL", werte)
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
            return len(werte)

    def kurz_belegt(self, d: waehlplan.Daten, ohne_e164: str | None = None) -> dict[str, str]:
        """Alle internen Nummern der Anlage und die Kurznummern der anderen Rufnummern, Nummer → Beschreibung"""
        belegt = {}
        for art, liste in (("Anschluss", d.anschluesse), ("Gruppe", d.gruppen), ("Fax", d.faxe)):
            belegt.update({x["nummer"]: f"{art} {x['name']}" for x in liste})
        for art, liste in (("Menü", d.menues), ("Konferenzraum", d.konferenzen), ("Jitsi-Raum", d.jitsi)):
            belegt.update({str(x["number"]): f"{art} {x.get('name') or x['number']}" for x in liste})
        belegt.update({r["kurz"]: f"Kurznummer von {r['e164']}" for r in d.rufnummern if r.get("kurz") and r["e164"] != ohne_e164})
        return belegt

    def _vorhanden(self, liste: list, feld: str, wert, was: str) -> dict:
        x = next((x for x in liste if x[feld] == wert), None)
        if x is None:
            raise AnlageError(f"{was} {wert} gibt es nicht.")
        return x

    @staticmethod
    def _id(key) -> int | str:
        return int(key) if re.fullmatch(r"[0-9]{1,9}", str(key)) else str(key)

    def _leitung(self, c, d: waehlplan.Daten, key: str, b: dict) -> dict:
        alt = {} if key == "neu" else self._vorhanden(d.leitungen, "id", self._id(key), "Die Leitung")
        art = b.get("art", alt.get("art"))
        if art not in LEITUNG_ARTEN:
            raise AnlageError("Art: provider, fritzbox, sip oder trunk.")
        # andere Art: deren Vorgaben statt der alten Werte (sonst bliebe z. B. „anmelden“ der Fritz!Box an einer TK-Anlage)
        roh = {**LEITUNG_ARTEN[art], **alt, **b} if alt.get("art", art) == art else {**alt, **LEITUNG_ARTEN[art], **b}
        w = {"art": art, "name": _name(roh),
             "standort": self._vorhanden(d.standorte, "id", self._id(roh.get("standort")), "Den Standort")["id"]}
        w["host"] = str(roh.get("host") or "").strip(" ").lower()
        if not RE_HOST.fullmatch(w["host"]) or w["host"] in (self.host_ip, "localhost", "127.0.0.1"):
            raise AnlageError("Server: Name oder IP-Adresse der Gegenstelle, nicht die der eigenen Anlage.")
        for feld, (erlaubt, meldung) in LEITUNG_WAHL.items():
            if roh[feld] not in erlaubt:
                raise AnlageError(meldung)
            w[feld] = roh[feld]
        for feld, (von, bis, was) in LEITUNG_ZAHL.items():
            if not re.fullmatch(r"[0-9]{1,5}", str(roh[feld])) or not von <= int(roh[feld]) <= bis:
                raise AnlageError(f"{was}: {von} bis {bis}.")
            w[feld] = int(roh[feld])
        for feld, was in (("anmelden", "Anmelden"), ("ausland", "Ausland"), ("t38", "Fax mit T.38")):
            if roh[feld] not in (0, 1):          # auch True und False
                raise AnlageError(f"{was}: ja oder nein.")
            w[feld] = int(roh[feld])
        w["benutzer"] = str(roh["benutzer"] or "").strip(" ")
        if not re.fullmatch(r"[!-~]{0,100}", w["benutzer"]):
            raise AnlageError("Benutzername: bis 100 Zeichen ohne Leerzeichen und Umlaute.")
        # fehlt oder leer: altes behalten, null: entfernen
        pw, gesetzt = b.get("kennwort", ""), alt.get("kennwort_gesetzt", False)
        if pw is None:
            gesetzt = False
        elif pw != "":
            if not isinstance(pw, str) or len(pw) > 128 or pw != pw.strip() or not pw.isprintable():
                raise AnlageError("Kennwort: bis 128 Zeichen, keine Leerzeichen am Anfang oder Ende.")
            gesetzt = True
        if not w["benutzer"] and (w["anmelden"] or w["absender"] == "konto"):
            raise AnlageError("Benutzername fehlt.")
        if w["anmelden"] and not gesetzt:
            raise AnlageError("Kennwort fehlt.")
        if w["transport"] == "tls" and not w["anmelden"]:
            raise AnlageError(TLS_OHNE_ANMELDUNG)
        if w["gerufen"] == "fest" and len([r for r in d.rufnummern if r["leitung"] == alt.get("id")]) > 1:
            raise AnlageError("„fest“ geht nur, wenn die Leitung höchstens eine Rufnummer hat.")
        if pw != "":
            try:
                w["kennwort"] = self.geheim.zu(pw) if pw else None
            except OSError as e:
                raise AnlageError(f"Das Kennwort lässt sich nicht speichern: {e}") from None
        if alt:
            c.execute(f"UPDATE leitung SET {', '.join(f'{k} = :{k}' for k in w)} WHERE id = :id", {**w, "id": alt["id"]})
            return {"zugang": pw != "" or any(w[k] != alt[k] for k in ("host", "port", "transport", "benutzer", "anmelden"))}
        return {"id": c.execute(f"INSERT INTO leitung ({', '.join(w)}) VALUES ({', '.join(':' + k for k in w)})", w).lastrowid}

    def _leitung_fuer(self, d: waehlplan.Daten, e164: str, b: dict) -> dict:
        """Leitung einer Rufnummer (Rufnummer- und Anschluss-Formular)"""
        l = self._vorhanden(d.leitungen, "id", self._id(b.get("leitung")), "Die Leitung")
        if l["gerufen"] == "fest" and any(r["leitung"] == l["id"] and r["e164"] != e164 for r in d.rufnummern):
            raise AnlageError(f"Die Leitung {l['name']} meldet die gerufene Nummer nicht, sie kann nur eine Rufnummer haben.")
        return l

    @staticmethod
    def eigene_rufnummer(d: waehlplan.Daten, a: dict) -> dict | None:
        """Rufnummer des Anschlusses: abgehend, wenn diese Rufnummer auf ihn zeigt (sonst ist abgehend nur die Nummer nach draußen)"""
        return next((r for r in d.rufnummern if a["abgehend"] and r["e164"] == a["abgehend"] and r["ziel"] == a["nummer"]), None)

    def _anschluss_rufnummer(self, c, d: waehlplan.Daten, key: str, b: dict, abgehend: str | None) -> str | None:
        """Feld rufnummer des Anschluss-Formulars: Zeile in rufnummer mit Ziel = Anschluss, abgehend = diese Rufnummer.
        Fehlt das Feld, bleibt alles; leer nimmt die eigene Rufnummer weg. Rückgabe: abgehend"""
        alt = next((self.eigene_rufnummer(d, a) for a in d.anschluesse if a["nummer"] == key), None)
        if "rufnummer" not in b:
            return alt["e164"] if alt else abgehend
        e164 = str(b.get("rufnummer") or "").strip()
        if e164:
            if not RE_E164.fullmatch(e164):
                raise AnlageError("Rufnummer: mit Landesvorwahl, zum Beispiel +4961871111.")
            r = next((r for r in d.rufnummern if r["e164"] == e164), None)
            if r and r["ziel"] != key:
                raise AnlageError(f"Die Rufnummer {e164} gehört schon zu {r['ziel']}.")
            l = self._leitung_fuer(d, e164, b)
        if alt and alt["e164"] != e164:
            c.execute("DELETE FROM rufnummer WHERE e164 = ? AND ziel = ?", (alt["e164"], key))
        if not e164:
            return None if alt and abgehend == alt["e164"] else abgehend
        c.execute("INSERT INTO rufnummer (e164, leitung, ziel) VALUES (?, ?, ?) ON CONFLICT (e164) DO UPDATE "
                  "SET leitung = excluded.leitung, ziel = excluded.ziel", (e164, l["id"], key))
        return e164

    def _rufnummer(self, c, d: waehlplan.Daten, key: str, b: dict, neu: bool) -> None:
        if not RE_E164.fullmatch(key):
            raise AnlageError("Rufnummer: mit Landesvorwahl, zum Beispiel +4961871111.")
        if not neu:
            self._vorhanden(d.rufnummern, "e164", key, "Die Rufnummer")
        elif any(r["e164"] == key for r in d.rufnummern):
            raise AnlageError(f"Die Rufnummer {key} gibt es schon.")
        l = self._leitung_fuer(d, key, b)
        ziel = str(b.get("ziel") or "")
        ki, person = waehlplan.ki_ziel(ziel)
        if ki:                      # KI-Empfang, ki:<anschluss> mit Vorauswahl der Person (kein Platz im Nummernraum)
            if person or ziel != "ki":
                self._vorhanden(d.anschluesse, "nummer", person, "Das Ziel")
        else:
            self._vorhanden(d.anschluesse + d.gruppen + list(d.faxe)
                            + [{"nummer": m["number"]} for m in d.menues + list(d.konferenzen) + list(d.jitsi)],
                            "nummer", ziel, "Das Ziel")
        try:
            if "kurz" in b:      # ohne das Feld (ältere Aufrufer, Assistent) bleibt die Kurznummer
                kurz = kurznummer.eingabe(str(b.get("kurz") or ""), key)
            else:
                kurz = next((r.get("kurz") or "" for r in d.rufnummern if r["e164"] == key), "")
            if kurz:
                kurznummer.frei(kurz, self.kurz_belegt(d, ohne_e164=key))
        except kurznummer.KurzError as e:
            raise AnlageError(str(e)) from None
        c.execute("INSERT INTO rufnummer (e164, leitung, ziel, kurz) VALUES (?, ?, ?, ?) ON CONFLICT (e164) DO UPDATE "
                  "SET leitung = excluded.leitung, ziel = excluded.ziel, kurz = excluded.kurz", (key, l["id"], ziel, kurz or None))

    def _postfach(self, c, d: waehlplan.Daten, key: str, b: dict) -> None:
        self._vorhanden(d.anschluesse + d.gruppen, "nummer", key, "Die Nummer")
        alt = next((p for p in d.postfaecher if p["nummer"] == key), {})
        an = b.get("eingeschaltet", bool(alt.get("eingeschaltet", True)))
        if not isinstance(an, bool):
            raise AnlageError("Postfach eingeschaltet: ja oder nein.")
        if not an and (stoert := self.menue_nutzer(d, key, ("voicemail",))):
            raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        pin, neue_pin = alt.get("pin", ""), b.get("pin") or ""        # fehlt oder leer: alte behalten
        if neue_pin:
            if not isinstance(neue_pin, str) or not RE_PIN.fullmatch(neue_pin):
                raise AnlageError("PIN: 4 bis 10 Ziffern.")
            pin = neue_pin
        elif not pin:
            if not an:
                return                # nie eingeschaltet gewesen
            raise AnlageError("PIN fehlt, 4 bis 10 Ziffern.")
        sek = str(b.get("sekunden", alt.get("sekunden", 25)))
        if not re.fullmatch(r"[0-9]{1,3}", sek) or not 5 <= int(sek) <= 120:
            raise AnlageError("Klingelzeit: 5 bis 120 Sekunden.")
        email = b.get("email", alt.get("email", "")) or ""
        if email and (not isinstance(email, str) or len(email) > 200 or not RE_EMAIL.fullmatch(email)):
            raise AnlageError("E-Mail: eine einzelne Adresse.")
        if neue_pin:
            # Eine am Telefon geänderte PIN steht im Spool und ginge vor. Asterisk liest sie nur neu, wenn sich
            # mailboxes.conf geändert hat, auch wenn dort dieselbe PIN steht.
            datei = self.dir / "mailboxes.conf"
            try:
                (self.spool / "default" / key / "secret.conf").unlink(missing_ok=True)
                if datei.exists():
                    os.utime(datei)
            except OSError as e:
                raise AnlageError(f"Die PIN lässt sich nicht ändern: {e}") from None
            self.offen.add(datei.name)
        c.execute("INSERT INTO postfach (nummer, eingeschaltet, pin, sekunden, email) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT (nummer) DO UPDATE SET eingeschaltet = excluded.eingeschaltet, pin = excluded.pin, "
                  "sekunden = excluded.sekunden, email = excluded.email", (key, int(an), pin, int(sek), email))

    def _menue(self, c, d: waehlplan.Daten, key: str, b: dict) -> dict:
        """Ergebnis: id, vorlesen = die Ansage muss (neu) entstehen"""
        alt = None if key == "neu" else self._vorhanden(d.menues, "id", self._id(key), "Das Menü")
        # Tasten und Aktionen kommen roh in den Wählplan: nur die bekannten, nur als Objekt
        tasten = b.get("keys") or {}
        if not isinstance(tasten, dict) or not all(isinstance(a, dict) or a is None for a in tasten.values()):
            raise menue.MenueFehler("Tasten: ungültige Angabe.")
        if fremd := [k for k in tasten if k not in menue.TASTEN]:
            raise menue.MenueFehler(f"Taste {fremd[0]!r} gibt es nicht, nur {''.join(menue.TASTEN)}.")
        if not all(isinstance(b.get(f), dict) or b.get(f) is None for f in ("on_timeout", "on_invalid")):
            raise menue.MenueFehler("Keine oder falsche Eingabe: ungültige Angabe.")
        ziele = {"dial": (lambda t: t in {x["nummer"] for x in [*d.anschluesse, *d.gruppen]},
                          "Durchstellen: Anschluss oder Gruppe auswählen."),
                 "voicemail": (lambda t: t in {p["nummer"] for p in d.postfaecher if p["eingeschaltet"]}, "Postfach auswählen."),
                 "conf": (lambda t: t in {str(r["id"]) for r in d.konferenzen}, "Konferenzraum auswählen."),
                 "jitsi": (lambda t: t in {j["number"] for j in d.jitsi}, "Jitsi-Raum auswählen.")}

        def frei(nummer: str) -> None:
            if not alt or nummer != alt["number"]:
                self._frei(d, nummer)
        m = menue.pruefen(b, d.menues, alt, ziele, frei, nummer_pflicht=True, namen=waehlplan.namen(d))
        if alt and m["number"] != alt["number"] and (stoert := [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == alt["number"]]):
            raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        text, voice, speed = self.sprache.eingabe(b["tts"] if isinstance(b.get("tts"), dict) else {})
        tts = {"text": text, "voice": voice, "speed": speed}
        # gilt, bis vorlesen() eine neue WAV ablegt
        erzeugt = {k: alt[k] for k in ("erzeugt", "erzeugt_saetze") if alt and alt.get(k)}
        werte = {"nummer": m["number"], "name": m["name"], "inhalt": json.dumps(
            {**{k: m[k] for k in ("timeout", "repeats", "direct", "sprache", "namen", "keys", "on_timeout", "on_invalid")},
             "tts": tts, **erzeugt})}
        if not alt:
            return {"id": c.execute("INSERT INTO menue (nummer, name, inhalt) VALUES (:nummer, :name, :inhalt)", werte).lastrowid,
                    "vorlesen": True}
        c.execute("UPDATE menue SET nummer = :nummer, name = :name, inhalt = :inhalt WHERE id = :id", {**werte, "id": alt["id"]})
        # nicht alt["tts"]: Der steht nach gescheiterter Sprachausgabe schon auf dem neuen Text, die WAV nicht
        return {"id": alt["id"], "vorlesen": alt.get("erzeugt") != tts or not alt["ansage"]}

    def _konferenz(self, c, d: waehlplan.Daten, key: str, b: dict) -> dict:
        alt = None if key == "neu" else self._vorhanden(d.konferenzen, "id", self._id(key), "Der Konferenzraum")
        name, nummer = _name(b), str(b.get("number") or "")
        if not alt or nummer != alt["number"]:
            self._frei(d, nummer)
        # Menüs springen per ID (conf-<id>), die Nummer ist ihnen gleich; nur Rufnummern zeigen auf die Nummer
        if alt and nummer != alt["number"] and (stoert := [f"Rufnummer {x['e164']}" for x in d.rufnummern if x["ziel"] == alt["number"]]):
            raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        try:
            inhalt = konferenz.einstellungen(b, {"default"})
        except konferenz.KonferenzFehler as e:
            raise AnlageError(str(e)) from None
        # nur ohne CME, dort gibt es das Feld nicht; fehlt es in der Eingabe, bleibt der Wert
        inhalt["aufzeichnen"] = bool(b["aufzeichnen"] if "aufzeichnen" in b else alt and alt.get("aufzeichnen"))
        werte = {"nummer": nummer, "name": name, "inhalt": json.dumps(inhalt)}
        if not alt:
            return {"id": c.execute("INSERT INTO konferenz (nummer, name, inhalt) VALUES (:nummer, :name, :inhalt)", werte).lastrowid}
        c.execute("UPDATE konferenz SET nummer = :nummer, name = :name, inhalt = :inhalt WHERE id = :id", {**werte, "id": alt["id"]})
        return {"id": alt["id"]}

    @classmethod
    def raum_nutzer(cls, d: waehlplan.Daten, r: dict) -> list[str]:
        """Rufnummern, die auf die Nummer des Raums zeigen, und Menüs mit Aktion conf auf ihn"""
        return ([f"Rufnummer {x['e164']}" for x in d.rufnummern if x["ziel"] == r["number"]]
                + cls.menue_nutzer(d, str(r["id"]), ("conf",)))

    def konferenzen_aussen(self, d: waehlplan.Daten) -> list[dict]:
        """Räume für die Oberfläche, dazu aktiv = Teilnehmer jetzt"""
        aktiv = self.konferenz_aktiv()
        return [{k: r[k] for k in ("id", "name", "number", "pin", "mpin", "max", "music", "announce")}
                | {"aufzeichnen": bool(r.get("aufzeichnen")), "aktiv": aktiv.get(f"cme-{r['id']}", 0)} for r in d.konferenzen]

    def konferenz_aktiv(self) -> dict[str, int]:
        """Teilnehmer je Raum (cme-<id>); ohne AMI oder bei Fehler leer"""
        if not self.ami:
            return {}
        try:
            return konferenz.teilnehmer(self.ami.command("confbridge list"))
        except OSError:
            return {}

    def ansage(self, mid: int) -> str:
        """Ansage erneut erzeugen (Knopf im Editor), dazu fehlende oder veraltete Sätze. Ergebnis: "" oder warum nicht"""
        return self.vorlesen(mid, True)[0]

    def vorlesen(self, mid: int, ansage: bool) -> tuple[str, bool]:
        """sounds/menue-<id>.wav aus dem Text des Menüs vorlesen (ansage: ja), dazu die fehlenden oder veralteten Sätze der
        Spracherkennung (menue-<id>-<v|f>-<ext>.wav); Sätze, die das Menü nicht mehr braucht, gehen. Ergebnis: Fehler ("" =
        keiner) und ob sich eine Datei geändert hat. Was nicht ging, bleibt beim Alten. Ohne die Sperre: Das erste Laden
        einer Stimme dauert lange. Hat inzwischen ein anderes Speichern den Text geändert, verfällt das Ergebnis; die
        Ansage zu dessen Text erzeugt dieses."""
        d = self.daten()
        m = next((m for m in d.menues if m["id"] == mid), None)
        if m is None:
            return f"Das Menü {mid} gibt es nicht.", False
        namen = waehlplan.namen(d)
        offen = menue.saetze_offen("menue", m, namen, set(m["satz_dateien"]).__contains__)
        soll = menue.satz_texte("menue", m, namen)
        if not ansage and not offen and set(m["satz_dateien"]) <= set(soll):
            return "", False
        tts, neu, fehler = m.get("tts"), {}, ""

        def tmp(name: str) -> Path:
            return self.sounds / f".{name}-{os.getpid()}-{threading.get_ident()}.tmp"
        try:
            if ansage:
                text, voice, speed = self.sprache.eingabe(tts or {})
                neu[f"menue-{mid}"] = self.sprache.fuer_telefon(self.sprache.vorlesen(text, voice, speed))
        except menue.MenueFehler as e:
            fehler = str(e)
        except Exception as e:  # noqa: BLE001 – Piper und ffmpeg: das Menü bleibt trotzdem gespeichert
            print(f"Anlage: Ansage für Menü {mid} nicht erzeugt ({type(e).__name__}: {e})", flush=True)
            fehler = f"Die Ansage ließ sich nicht erzeugen: {type(e).__name__}: {e}"
        if ansage and f"menue-{mid}" not in neu:
            return fehler, False        # ohne die Ansage auch keine Sätze: sie gehören zu ihrer Stimme
        gescheitert = []
        for datei, t in offen.items():          # einzeln: was gelang, bleibt
            try:
                neu.update(self.sprache.saetze({datei: t}, tts))
            except Exception as e:  # noqa: BLE001 – wie oben
                print(f"Anlage: Satz {datei} für Menü {mid} nicht erzeugt ({type(e).__name__}: {e})", flush=True)
                gescheitert.append(f"{datei} ({str(e) if isinstance(e, menue.MenueFehler) else type(e).__name__ + ': ' + str(e)})")
        if gescheitert:
            fehler = "Die Sätze ließen sich nicht erzeugen: " + "; ".join(gescheitert)
        try:
            self.sounds.mkdir(parents=True, exist_ok=True)
            for name, audio in neu.items():
                tmp(name).unlink(missing_ok=True)
                with os.fdopen(os.open(tmp(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as f:
                    f.write(audio)
            with self.lock:
                c = self.db.anlage()
                zeile = c.execute("SELECT inhalt FROM menue WHERE id = ?", (mid,)).fetchone()
                if zeile is None:
                    return "Das Menü wurde inzwischen gelöscht.", False
                inhalt = json.loads(zeile[0])
                if inhalt.get("tts") != tts:
                    return "", False
                d = self.daten()
                soll = menue.satz_texte("menue", next(x for x in d.menues if x["id"] == mid), waehlplan.namen(d))
                stempel = {k: v for k, v in (inhalt.get("erzeugt_saetze") or {}).items() if k in soll}
                for name in neu:
                    tmp(name).replace(self.sounds / f"{name}.wav")
                    if name != f"menue-{mid}":
                        stempel[name] = menue.satz_stempel(offen[name], tts)
                for name in set(self.satz_dateien(mid)) - set(soll):
                    (self.sounds / f"{name}.wav").unlink(missing_ok=True)
                    stempel.pop(name, None)
                inhalt = {**inhalt, **({"erzeugt": tts} if ansage else {}), "erzeugt_saetze": stempel}
                if not stempel:
                    inhalt.pop("erzeugt_saetze")
                c.execute("UPDATE menue SET inhalt = ? WHERE id = ?", (json.dumps(inhalt), mid))
        except OSError as e:
            print(f"Anlage: Ansage für Menü {mid} nicht abgelegt ({e})", flush=True)
            return f"Die Ansage ließ sich nicht ablegen: {e}", False
        finally:
            for name in neu:
                tmp(name).unlink(missing_ok=True)
        return fehler, True

    def speichern(self, art: str, key: str, b: dict) -> dict:
        with self.lock:
            d, c, neu = self.daten(), self.db.anlage(), b.get("neu") is True
            modul.pruefen(modul.aus(self.db), art, b, d)
            if art == "leitung":
                return self._leitung(c, d, key, b)
            if art == "menue":
                return self._menue(c, d, key, b)
            if art == "konferenz":
                return self._konferenz(c, d, key, b)
            if art == "rufnummer":
                self._rufnummer(c, d, key, b, neu)
            elif art == "postfach":
                self._postfach(c, d, key, b)
            elif art == "standort":
                werte = {"name": _name(b), "vorwahl": str(b.get("vorwahl") or "").strip().removeprefix("0")}
                if not re.fullmatch(r"([1-9][0-9]{1,4})?", werte["vorwahl"]):
                    raise AnlageError("Vorwahl: nur Ziffern, zum Beispiel 06187.")
                alt = {} if key == "neu" else self._vorhanden(d.standorte, "id", self._id(key), "Den Standort")
                notruf = b.get("notruf_leitung", alt.get("notruf_leitung"))
                if notruf is not None:
                    notruf = self._vorhanden(d.leitungen, "id", self._id(notruf), "Die Leitung")["id"]
                # Adresse des Proxys (die Zentrale verbindet sich); fehlt das Feld, bleibt sie
                import standort_proxy
                try:
                    werte["adresse"] = standort_proxy.adresse_pruefen(b.get("proxy_adresse", alt.get("proxy_adresse")))
                except ValueError as e:
                    raise AnlageError(str(e)) from None
                if not alt:
                    return {"id": c.execute("INSERT INTO standort (name, vorwahl, notruf_leitung, proxy_adresse) "
                                            "VALUES (:name, :vorwahl, :notruf, :adresse)", {**werte, "notruf": notruf}).lastrowid}
                c.execute("UPDATE standort SET name = :name, vorwahl = :vorwahl, notruf_leitung = :notruf, proxy_adresse = :adresse "
                          "WHERE id = :id", {**werte, "notruf": notruf, "id": alt["id"]})
            elif art == "fax":
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.faxe, "nummer", key, "Die Faxnummer")
                abgehend = str(b.get("abgehend") or "").strip() or None
                if abgehend and not any(r["e164"] == abgehend for r in d.rufnummern):
                    raise AnlageError(f"Die Rufnummer {abgehend} gibt es nicht.")
                mail = str(b.get("mail") or "").strip()
                if mail and not RE_EMAIL.fullmatch(mail):
                    raise AnlageError("E-Mail-Adresse ungültig.")
                c.execute("INSERT INTO fax (nummer, name, mail, abgehend) VALUES (?, ?, ?, ?) "
                          "ON CONFLICT (nummer) DO UPDATE SET name = excluded.name, mail = excluded.mail, "
                          "abgehend = excluded.abgehend", (key, _name(b), mail, abgehend))
            elif art == "anschluss":
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.anschluesse, "nummer", key, "Den Anschluss")
                abgehend = str(b.get("abgehend") or "").strip() or None
                if abgehend and not str(b.get("rufnummer") or "").strip() and not any(r["e164"] == abgehend for r in d.rufnummern):
                    raise AnlageError(f"Die Rufnummer {abgehend} gibt es nicht.")
                name = _name(b)
                standort = self._vorhanden(d.standorte, "id", self._id(b.get("standort")), "Den Standort")["id"]
                abgehend = self._anschluss_rufnummer(c, d, key, b, abgehend)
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

    def loeschen(self, art: str, key: str, nachrichten: bool = False) -> None:
        """nachrichten: auch, wenn im Postfach noch welche liegen"""
        with self.lock:
            d, c = self.daten(), self.db.anlage()
            if art == "standort":
                s = self._vorhanden(d.standorte, "id", self._id(key), "Den Standort")
                stoert = ([f"Anschluss {a['nummer']}" for a in d.anschluesse if a["standort"] == s["id"]]
                          + [f"Leitung {l['name']}" for l in d.leitungen if l["standort"] == s["id"]]
                          + (["Standort-Proxy"] if s["proxy"] else []))
                if not stoert and len(d.standorte) == 1:
                    raise AnlageError("Der letzte Standort bleibt.")
                sql, wert = "DELETE FROM standort WHERE id = ?", s["id"]
            elif art == "leitung":
                l = self._vorhanden(d.leitungen, "id", self._id(key), "Die Leitung")
                stoert = ([f"Rufnummer {r['e164']}" for r in d.rufnummern if r["leitung"] == l["id"]]
                          + [f"Notruf am Standort {s['name']}" for s in d.standorte if s["notruf_leitung"] == l["id"]])
                sql, wert = "DELETE FROM leitung WHERE id = ?", l["id"]
            elif art == "menue":
                m = self._vorhanden(d.menues, "id", self._id(key), "Das Menü")
                stoert = ([f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == m["number"]]
                          + [f"Menü {x['name']}" for x in d.menues if x["id"] != m["id"] and str(m["id"]) in menue.ivr_ziele(x)])
                sql, wert = "DELETE FROM menue WHERE id = ?", m["id"]
            elif art == "konferenz":
                r = self._vorhanden(d.konferenzen, "id", self._id(key), "Der Konferenzraum")
                stoert = self.raum_nutzer(d, r)
                sql, wert = "DELETE FROM konferenz WHERE id = ?", r["id"]
            elif art == "rufnummer":
                self._vorhanden(d.rufnummern, "e164", key, "Die Rufnummer")
                stoert = ([f"Anschluss {a['nummer']}" for a in d.anschluesse if a["abgehend"] == key]
                          + [f"Fax {f['nummer']}" for f in d.faxe if f["abgehend"] == key])
                sql, wert = "DELETE FROM rufnummer WHERE e164 = ?", key
            elif art == "fax":
                self._vorhanden(d.faxe, "nummer", key, "Die Faxnummer")
                stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == key]
                sql, wert = "DELETE FROM fax WHERE nummer = ?", key
            else:
                liste, was = (d.anschluesse, "Den Anschluss") if art == "anschluss" else (d.gruppen, "Die Gruppe")
                self._vorhanden(liste, "nummer", key, was)
                eigene = next((self.eigene_rufnummer(d, a) for a in d.anschluesse if a["nummer"] == key), None) if art == "anschluss" else None
                stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == key and r is not eigene] + self.menue_nutzer(d, key)
                if art == "anschluss":
                    ki = self.db.get("ki-empfang", {})
                    stoert = ([f"Gerät {g['name']}" for g in self.geraete(key)]
                              + [f"Gruppe {g['nummer']}" for g in d.gruppen if key in g["mitglieder"]] + stoert
                              + [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == f"ki:{key}"]
                              + [f"KI-Empfang ({p.get('name')})" for p in ki.get("personen") or []
                                 if isinstance(p, dict) and p.get("anschluss") == key])
                sql, wert = f"DELETE FROM {art} WHERE nummer = ?", key
            if stoert:
                raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
            if art not in ("anschluss", "gruppe"):
                c.execute(sql, (wert,))
                if art == "leitung":
                    self._aus_aufzeichnung(wert)
                if art == "menue":
                    self.ansage_datei(wert).unlink(missing_ok=True)
                    for name in self.satz_dateien(wert):
                        (self.sounds / f"{name}.wav").unlink(missing_ok=True)
                return
            n = len(list_messages(self.spool, key))
            if n and not nachrichten:
                raise AnlageError(f"Im Postfach {'liegt noch 1 Nachricht' if n == 1 else f'liegen noch {n} Nachrichten'}.")
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute(sql, (wert,))
                if eigene:
                    c.execute("DELETE FROM rufnummer WHERE e164 = ? AND ziel = ?", (eigene["e164"], key))
                c.execute("DELETE FROM postfach WHERE nummer = ?", (key,))
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise

    def _aus_aufzeichnung(self, leitung: int) -> None:
        """Eine gelöschte Leitung verschwindet aus den aufgezeichneten, sonst wäre eine spätere mit derselben ID gleich dabei"""
        s = self.db.get("cme-recording", {})
        if isinstance(s, dict) and leitung in [x for x in s.get("leitungen") or [] if isinstance(x, int)]:
            s["leitungen"] = [x for x in s["leitungen"] if x != leitung]
            self.db.put("cme-recording", s)

    def postfach_leeren(self, nummer: str) -> str:
        """Nachrichten und Ansagen eines gelöschten Postfachs entfernen, sonst bekäme sie der Nächste mit dieser Nummer.
        Erst, wenn Asterisk das Postfach nicht mehr kennt. Ergebnis: Warnung"""
        try:
            shutil.rmtree(self.spool / "default" / nummer)
        except FileNotFoundError:
            pass
        except OSError as e:
            return f"Die Nachrichten von {nummer} ließen sich nicht löschen: {e}"
        return ""


class Mithoerer:
    """Gibt die Ereignisse des gemeinsamen AMI-Stroms (halten.py) an Nachrichtenanzeige, Aufnahmen und den Echotest
    des Einrichtungsassistenten weiter"""

    def __init__(self, lampe: Lampe, aufnahmen, echo=None, praesenz=None, leitungsanzeige=None):
        self.lampe, self.aufnahmen, self.echo, self.praesenz = lampe, aufnahmen, echo, praesenz
        self.leitungsanzeige = leitungsanzeige      # cisco_dialog.Quelle

    def handle(self, event: dict) -> None:
        try:
            self.aufnahmen.ereignis(event)
        except Exception as e:  # noqa: BLE001   die Nachrichtenanzeige und das Halten gehen weiter
            print(f"Aufnahmen: {type(e).__name__}: {e}", flush=True)
        if self.echo:
            try:
                self.echo.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Echotest: {type(e).__name__}: {e}", flush=True)
        if self.praesenz:
            try:
                self.praesenz.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Besetztanzeige: {type(e).__name__}: {e}", flush=True)
        if self.leitungsanzeige:
            try:
                self.leitungsanzeige.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Leitungsanzeige: {type(e).__name__}: {e}", flush=True)
        self.lampe.handle(event)

    def alle(self) -> None:
        self.aufnahmen.verbunden_neu()
        if self.praesenz:
            try:
                self.praesenz.alle()
            except Exception as e:  # noqa: BLE001   die Nachrichtenanzeige geht weiter
                print(f"Besetztanzeige: {type(e).__name__}: {e}", flush=True)
        if self.leitungsanzeige:
            try:
                self.leitungsanzeige.alle()
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Leitungsanzeige: {type(e).__name__}: {e}", flush=True)
        self.lampe.alle()


def aufnahme_registrieren(app, an: AsteriskAnlage, demo: bool, cfgdir: Path, verbindung) -> None:
    """Aufzeichnung im Tab Aufzeichnung: derselbe Tab und dieselbe API wie mit CME, der Treiber ist aufnahme.Aufnahmen"""
    import aufnahme
    import recording
    recdir = Path(tempfile.gettempdir()) / "cme-web-demo-rec" if demo else Path(os.environ.get("VM_REC_DIR", "/data/recordings"))
    an.aufnahmen = aufnahme.Aufnahmen(
        verbindung, an.db, cfgdir, an.sprache, aufnahme.eingang_pfad(), recdir,
        leitungen=lambda: an.daten().leitungen, namen=lambda: {a["nummer"]: a["name"] for a in an.daten().anschluesse},
        laden=an.schreiben)

    def postfach_adressen() -> dict[str, str]:
        return {p["nummer"]: p["email"] for p in an.daten().postfaecher if p.get("email")}
    recording.register_anlage(app, demo, {
        "cfgdir": cfgdir, "db": an.db, "treiber": an.aufnahmen,
        "numbers": lambda: [{"number": a["nummer"], "name": a["name"]} for a in an.daten().anschluesse],
        "own": lambda: [r["e164"] for r in an.daten().rufnummern],
        "vm_emails": postfach_adressen, "mail_ready": demo or bool(os.environ.get("VM_SMTP_USER")),
        "tts_info": an.sprache.info, "host_ip": an.host_ip,
        "raeume_aufzeichnen": lambda: any(r.get("aufzeichnen") for r in an.daten().konferenzen)})


def gateway_namen_setzen(cfgdir: Path, domains: list[str], client=None) -> bool:
    """Nach einem Zertifikat: SIP_GW_NAME und SIP_PUBLIC_DOMAIN = erster Name, über den Agent (er legt Kamailio neu an,
    dann startet es mit WITH_EXT). Nur bei Abweichung von der Umgebung von cme-web (kommt aus .env), sonst würde jede Verlängerung Gespräche abbrechen
    (ein erneuertes Zertifikat übernimmt Kamailio selbst). True, wenn der Agent gerufen wurde."""
    if not domains:
        return False
    name = domains[0]
    if name.startswith("*."):               # Platzhalter taugt nicht als Name des Gateways
        return False
    if client is None:
        url = os.environ.get("AGENT_URL", "").strip()
        if not url:
            return False
        import dienste
        client = dienste.Client(url, os.environ.get("AGENT_TOKEN", ""))
    if name == os.environ.get("SIP_GW_NAME") and name == os.environ.get("SIP_PUBLIC_DOMAIN"):
        return False        # web wird mit den Werten aus .env erzeugt: stimmen sie, ist alles gesetzt
    client.aufruf("PUT", "/umgebung", {"SIP_GW_NAME": name, "SIP_PUBLIC_DOMAIN": name}, zeitlimit=180)
    return True


def acme_haken_setzen(cfgdir: Path) -> None:
    """Nach jedem Zertifikat (und beim Start): erst die Datei für Traefik, zuletzt das Gateway (der Agent erzeugt dabei
    auch cme-web neu, alles davor muss also schon erledigt sein)"""
    import acme
    acme.nach_ausstellung[:] = [lambda _domains: traefik_dyn.aktualisieren(cfgdir),
                                lambda domains: gateway_namen_setzen(cfgdir, domains)]


class JitsiAnlage:
    """Was jitsi.register im Betrieb ohne CME von der Anlage braucht. Räume stehen im Dokument cme-jitsi, ihre Nummern im
    gemeinsamen Nummernraum. Fehler als JitsiError (Fehlerbehandlung des Tabs Jitsi)."""

    def __init__(self, an: "AsteriskAnlage"):
        self.an, self.lock = an, an.lock

    def _ohne_jitsi(self) -> waehlplan.Daten:
        return dataclasses.replace(self.an.daten(), jitsi=())

    def nummer_frei(self, nummer: str) -> None:
        """Gegen alle anderen Nummern der Anlage; die Räume selbst ersetzt das Speichern als Ganzes"""
        import jitsi
        if "jitsi" in modul.aus(self.an.db):
            raise jitsi.JitsiError(str(modul._ausgeschaltet("jitsi")))
        try:
            self.an._frei(self._ohne_jitsi(), nummer)
        except AnlageError as e:
            raise jitsi.JitsiError(str(e)) from None

    def noch_benutzt(self, weg: set) -> None:
        """Weggefallene Nummern (gelöscht oder umnummeriert), auf die eine Rufnummer oder ein Menü zeigt"""
        import jitsi
        d = self.an.daten()
        stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in weg]
        for nr in sorted(weg):
            stoert += [x for x in self.an.menue_nutzer(d, nr, ("jitsi",)) if x not in stoert]
        if stoert:
            raise jitsi.JitsiError("Wird noch benutzt: " + ", ".join(stoert) + ".")

    def wahlplan_neu(self) -> None:
        self.an.schreiben()


def register(app, router, demo: bool, cfgdir: Path) -> None:
    """Ersetzt im Betrieb ohne CME den größten Teil von cme_web.create_app"""
    import acme
    import anlage
    import phoneapp
    import phonebook
    import portal
    import postfach
    import sharedline
    import standort_proxy

    an = app.config["ANLAGE"] = anlage.create(app, router, cfgdir, demo)

    def nicht(*_a, **_k):
        raise RuntimeError("In diesem Betrieb gibt es keine CME.")
    phonebook.register(app, router, nicht, demo, cfgdir, os.environ.get("VM_HOST_IP", ""))
    postfach.register(app, an)
    portal.register(app, router, demo, cfgdir)
    phoneapp.register(app, router, demo, cfgdir)
    acme.register(app, demo, cfgdir, Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")))
    import push_zentrale                 # B4: Schlüssel des zentralen Push-Dienstes, Überwachung, Ports von außen
    push_zentrale.register(app, cfgdir, Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))).starten()
    traefik_dyn.aktualisieren(cfgdir)    # Installation: Router und Zertifikat für Traefik (sonst nichts)
    acme_haken_setzen(cfgdir)
    mobil, postfaecher = app.config["PHONEAPP_MOBILE"], app.config["VOICEMAIL"]
    app_gemeldet = mobil["app_registered"]

    def gemeldet(geraet: str, da: bool) -> None:
        app_gemeldet(geraet, da)
        if da and an.lampe:                              # eigener Thread: hier kommen alle Meldungen von Kamailio an
            threading.Thread(target=an.lampe.angemeldet, args=(geraet,), daemon=True).start()
    mobil["app_registered"] = gemeldet
    sharedline.register(app, router, demo, cfgdir)
    standort_proxy.register(app, an)
    import standort_status               # T2: Zustand je Standort, Mail bei Tunnelausfall
    standort_status.register(app, an, open_db(cfgdir), Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")), demo)
    import cisco_web                     # Cisco-Telefone: Gerätedaten, Telefondateien, Neustart
    cisco_web.register(app, an)["starten"]()
    import sip_trace_web                 # SIP-Trace je Gerät oder Leitung (Kamailio spiegelt per HEP, nur während eines Traces)
    sip_trace_web.register(app, an, cfgdir, demo)

    @app.errorhandler(404)
    def nicht_da(_e):
        return jsonify(ok=False, error="Nicht gefunden."), 404

    @app.errorhandler(AnlageError)
    @app.errorhandler(menue.MenueFehler)
    @app.errorhandler(modul.ModulFehler)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/anlage.js")
    def anlage_js():
        return send_file(BASE / "static" / "anlage.js", mimetype="text/javascript", max_age=0)

    import dienste
    agent_url = os.environ.get("AGENT_URL", "").strip()
    abgleichen = modul.register(app, an, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "")) if agent_url else None)
    import fax_anlage                    # Faxnummern: Ablage und Versand (Benutzerseite wie mit CME)
    fax_anlage.register(app, an, demo)
    import ki_einstellung                # KI-Empfang: Einstellung, Home Assistant, /api/ki
    ki_einstellung.register(app, an)
    import jitsi                         # Jitsi-Räume: Nummern im Nummernraum, Warteraum liest JITSI_RAUM, keine Dial-Peers
    jitsi.register(app, router, nicht, demo, cfgdir, ami=an.ami, anlage=JitsiAnlage(an))
    import setupstatus
    setupstatus.register_anlage(app, an, cfgdir)    # Tab „Einrichtung“
    import einrichtung
    # Assistent: im Installationsstack leitet / dorthin um, bis er abgeschlossen ist (Testanlage: nie)
    assistent = einrichtung.register(app, an, cfgdir, installation=bool(agent_url))
    dienste.aus_umgebung(app, abgleichen)   # Karte „Dienste und Updates“ nur mit AGENT_URL (installation/)
    if agent_url:                           # Einstellungen der .env in der Oberfläche (umgebung.py)
        import umgebung
        umgebung.register(app, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "")),
                          Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")), gekoppelt=lambda: an.db.anlage().execute(
                              "SELECT COUNT(*) FROM standort WHERE proxy = 1 AND wg_ip IS NOT NULL").fetchone()[0])

    @app.get("/static/umgebung.js")
    def anlage_umgebung_js():           # ohne AGENT_URL gibt es die API nicht (404), die Karten bleiben verborgen
        return send_file(BASE / "static" / "umgebung.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/dienste.js")
    def anlage_dienste_js():            # ohne AGENT_URL gibt es die API nicht, die Datei meldet das und bleibt still
        return send_file(BASE / "static" / "dienste.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/module.js")
    def anlage_module_js():             # Tab „Module“ (Karte auch im Einrichtungsassistenten)
        return send_file(BASE / "static" / "module.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/zugriff.js")
    def anlage_zugriff_js():            # Karte „Anmeldung und Zugriff“; ohne eigenes Passwort gibt es die API nicht (404)
        return send_file(BASE / "static" / "zugriff.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/menue.js")
    def anlage_menue_js():      # Editor der Ansagemenüs; mit CME liefert ihn vmapps aus
        return send_file(BASE / "static" / "menue.js", mimetype="text/javascript", max_age=0)

    @app.get("/")
    def index():
        # Die Anmeldung (auth.require_login) kommt vorher: Erst mit eigenem Passwort geht es hier weiter
        # ?anlage=1: Links aus dem Assistenten in die Tabs führen nicht wieder in den Assistenten
        if agent_url and request.args.get("anlage") != "1" and not assistent.stand()["abgeschlossen"]:
            return redirect("/einrichtung")
        # eigene Startseite, nur Kopf und Stile aus der Oberfläche der CME
        kopf = (BASE / "static" / "index.html").read_text(encoding="utf-8").split("</head>", 1)[0]
        return (kopf.replace("<title>CME Telefonanlage</title>", "<title>Telefonanlage</title>") + "</head>\n"
                + (BASE / "static" / "anlage.html").read_text(encoding="utf-8")), 200, {
            "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}

    @app.get("/api/anlage")
    def anlage_get():
        d, weg = an.daten(), modul.aus(an.db)
        zustand, verbraucht = an.zustand(d.leitungen), an.verbraucht() if d.leitungen else {}
        mit_sprache = any(m.get("sprache") for m in d.menues)      # sonst den Dienst gar nicht fragen
        erkennung = menue.erkennung() if mit_sprache else None
        unbekannt = menue.unbekannte(d.menues, waehlplan.namen(d)) if erkennung else {}
        return jsonify(ok=True, standorte=d.standorte, gruppen=d.gruppen, rufnummern=d.rufnummern,
                       leitungen=[{**l, "zustand": zustand.get(l["id"], ""),
                                   "verbraucht": verbraucht.get(l["id"], 0)} for l in d.leitungen],
                       hinweise=hinweise(d, zustand, verbraucht, an.unaufloesbar), vorgaben=LEITUNG_ARTEN, host_ip=an.host_ip,
                       einstellungen=an.einstellungen(), module={k: k not in weg for k in modul.MODULE}, aufzeichnung={"immer": waehlplan.aufnahme_modus(d) == "always"}, meldung=" ".join([an.meldung, *db.problems()]).strip(),
                       postfaecher=an.postfaecher(d), konferenzen=an.konferenzen_aussen(d), menues=[menue_aussen(m, unbekannt.get(m["id"], [])) for m in d.menues],
                       sprache={**an.sprache.info(), "erkennung": erkennung}, mail=all(os.environ.get(f"VM_SMTP_{x}", "").strip() for x in ("HOST", "USER")),
                       anschluesse=[{**a, "geraete": an.geraete(a["nummer"]), **eigene(d, a)} for a in d.anschluesse], faxe=d.faxe,
                       jitsi=[{k: j[k] for k in ("number", "room", "name")} for j in d.jitsi],
                       ki_personen=[{"name": p.get("name"), "anschluss": p.get("anschluss")}       # Zielauswahl „KI-Empfang (<Person>)“
                                    for p in an.db.get("ki-empfang", {}).get("personen") or [] if isinstance(p, dict)],
                       kurz_muster=kurznummer.standard(an.db))

    def eigene(d: waehlplan.Daten, a: dict) -> dict:
        r = an.eigene_rufnummer(d, a)
        return {"rufnummer": r["e164"] if r else "", "leitung": r["leitung"] if r else None}

    def menue_aussen(m: dict, unbekannt: list[str]) -> dict:
        """Menü für die Oberfläche: ohne die internen Felder, mit den Wörtern, die die Erkennung nicht kennt"""
        return {**{k: v for k, v in m.items() if k not in ("erzeugt", "erzeugt_saetze", "satz_dateien")}, "unbekannt": unbekannt,
                "unbekannt_namen": menue.unbekannte_namen(m, unbekannt)}

    def schreiben() -> None:
        an.schreiben()
        an.standort_proxy_schreiben()          # Peer-Liste und standorte bleiben mit der Datenbank im Einklang
        if an.lampe:
            an.lampe.alle()

    def geaendert(**mehr):
        schreiben()
        return jsonify(ok=True, warnung=an.meldung, **mehr)

    ARTEN = ("standort", "anschluss", "gruppe", "leitung", "rufnummer", "menue", "konferenz", "fax")

    class KurzQuelle:                   # Rufnummern der Anlage für kurznummer_web
        def liste(self):
            return [{"e164": r["e164"], "kurz": r.get("kurz") or ""} for r in an.daten().rufnummern]

        def belegt(self):
            return an.kurz_belegt(an.daten(), ohne_e164="")

        def setzen(self, neu):
            n = an.kurz_setzen(neu)
            if n:
                schreiben()
            return n
    kurznummer_web.register(app, an.db, KurzQuelle)

    @app.put("/api/anlage/einstellungen")
    def anlage_einstellungen():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict) or not isinstance(b.get("hinweis_ruf"), bool):
            raise AnlageError("Ungültige Anfrage.")
        an.db.put("cme-anlage", {"hinweis_ruf": b["hinweis_ruf"]})
        return jsonify(ok=True)

    @app.put("/api/anlage/<art>/<key>")
    def anlage_put(art, key):
        if art not in (*ARTEN, "postfach"):
            abort(404)
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise AnlageError("Ungültige Anfrage.")
        try:
            if art == "konferenz" and b.get("aufzeichnen") is True:
                an.ansage_fuer_raum()
            mehr = an.speichern(art, key, b)
            if art == "menue":
                # Erst Menü und Wählplan, dann die Ansage. Scheitert sie, bleibt das Menü mit der alten Ansage oder dem Piepton.
                vorlesen = mehr.pop("vorlesen")
                schreiben()
                fehler, geschrieben = an.vorlesen(mehr["id"], vorlesen)
                if geschrieben:
                    schreiben()                          # der Wählplan nennt jetzt die Dateien (statt beep)
                d = an.daten()
                m = next((m for m in d.menues if m["id"] == mehr["id"]), {})
                unbekannt = menue.unbekannte([m], waehlplan.namen(d)).get(m["id"], []) if m else []
                return jsonify(ok=True, warnung=an.meldung, ansage_fehler=fehler, ansage_veraltet=m.get("ansage_veraltet", False),
                               unbekannt=unbekannt, unbekannt_namen=menue.unbekannte_namen(m, unbekannt), **mehr)
            zugang = mehr.pop("zugang", False)           # neue Leitungen melden sich von selbst an
            antwort = geaendert(**mehr)
            if zugang:
                an.anmelden(key)
            return antwort
        except sqlite3.IntegrityError:
            raise AnlageError("Die Angaben passen nicht zusammen, bitte die Seite neu laden.") from None

    @app.delete("/api/anlage/<art>/<key>")
    def anlage_delete(art, key):
        if art not in ARTEN:
            abort(404)
        an.loeschen(art, key, request.args.get("nachrichten") == "1")
        schreiben()
        warnung = an.postfach_leeren(key) if art in ("anschluss", "gruppe") else ""
        return jsonify(ok=True, warnung=" ".join(w for w in (an.meldung, warnung) if w))

    @app.post("/api/anlage/menue/<int:mid>/ansage")
    def menue_ansage_neu(mid):
        if fehler := an.ansage(mid):
            raise AnlageError(fehler)
        return geaendert()

    @app.get("/api/anlage/menue/<int:mid>/ansage")
    def menue_ansage(mid):
        datei = an.ansage_datei(mid)
        if not any(m["id"] == mid for m in an.daten().menues) or not datei.exists():
            abort(404)
        return send_file(datei, mimetype="audio/wav", max_age=0)

    @app.post("/api/anlage/sprache/probe")
    def sprache_probe():
        b = request.get_json(force=True, silent=True)
        text, voice, speed = an.sprache.eingabe(b if isinstance(b, dict) else {})
        try:
            audio = an.sprache.fuer_telefon(an.sprache.vorlesen(text, voice, speed))
        except menue.MenueFehler:
            raise
        except Exception as e:  # noqa: BLE001 – Piper und ffmpeg, wie ansage()
            print(f"Anlage: Probehören gescheitert ({type(e).__name__}: {e})", flush=True)
            raise AnlageError(f"Die Ansage ließ sich nicht erzeugen: {type(e).__name__}: {e}") from None
        return audio, 200, {"Content-Type": "audio/wav", "Cache-Control": "no-store"}

    def leitungsanzeige(verbindung):
        """Gespräche der Geräte an die dialog-Abos der Cisco-Telefone (gesendet vom SIP-Teil, sharedline.Agent)"""
        abos = app.config.get("CISCO_DIALOG")
        if abos is None:
            return None

        def senden(liste: list) -> None:
            agent = app.config["SHAREDLINE_AGENT"]()
            if agent:
                agent.senden(liste)
        return cisco_dialog.Quelle(abos, verbindung, senden, bereit=lambda: app.config["SHAREDLINE_AGENT"]() is not None)

    an.schreiben()
    verbindung = ereignisse() if an.ami else None
    aufnahme_registrieren(app, an, demo, cfgdir, verbindung)
    if an.ami:
        host = os.environ.get("VM_HOST_IP", "").strip()
        an.lampe = Lampe(verbindung, lambda nr: an.nachrichtenstand(postfaecher["boxes"](nr)), an.telefone,
                         lambda box: [a["nummer"] for a in an.daten().anschluesse if box in postfaecher["boxes"](a["nummer"])], host)

        def mit_abo(nummer: str) -> list[str]:
            """Tischtelefone der Nummer mit dialog-Abo (Leitungsanzeige): Der Hinweis-Anruf lässt sie aus"""
            abos = app.config.get("CISCO_DIALOG")
            if abos is None:
                return []
            return sorted(name for name, nr in an.telefone().items() if nr == nummer and abos.hat_abo(name))

        an.halten = Halten(verbindung, app.config["PHONEAPP_MOBILE"]["notify_held"], os.environ.get("SIP_DOMAIN", "").strip(),
                           host, klingeln=lambda: an.einstellungen()["hinweis_ruf"], ohne=mit_abo, auch=Mithoerer(an.lampe, an.aufnahmen, einrichtung.Echotest(assistent),
                                          praesenz_ami.PraesenzAmi(app.config["PRAESENZ"], verbindung) if app.config.get("PRAESENZ") else None,
                                          leitungsanzeige(verbindung)))
        an.halten.start()
        import ki_empfang                # KI-Empfang: ARI-App ki-empfang (nur mit ARI_URL und ARI_PASS)
        if not demo:
            ki_empfang.register(app, an)
    if not demo:
        threading.Thread(target=an.nachholen, daemon=True, name="anlage").start()
