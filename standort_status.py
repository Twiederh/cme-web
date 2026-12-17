"""Zustand je Standort-Proxy (T2): Tunnel (wg/status.json), Abruf, angemeldete Geräte, Notrufweg.
Für Statusseite, Karte „Standorte“ und die Mail bei Tunnelausfall. Reine Funktionen plus eine Wache."""
import json
import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

import push_zentrale
from jitsi import send_mail

log = logging.getLogger("standort_status")

TUNNEL_GESUND = 180      # s seit dem letzten Handshake
ABRUF_GESUND = 180       # s seit dem letzten Abruf des Proxys
STATUS_ALT = 60          # s, danach gilt wg/status.json als veraltet (wg schreibt in jedem Takt)
AUSFALL_MELDEN = 600     # s Tunnelausfall bis zur Mail
TAKT = 60
RE_PFAD_HOST = re.compile(r"sip:(?:[^@>;,\s]*@)?([^:;>,\s]+)")


def wg_status(datadir: Path, jetzt: float) -> dict | None:
    """Inhalt von wg/status.json; None, wenn die Datei fehlt, kaputt oder veraltet ist (Dienst wg läuft nicht)"""
    try:
        j = json.loads((Path(datadir) / "wg" / "status.json").read_text())
        zeit = float(j["zeit"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(j.get("peers"), dict) or jetzt - zeit > STATUS_ALT:
        return None
    return j


def _kontakte(x):
    """Alle Einträge mit einem Path im ul.dump, gleich wie tief sie stehen"""
    if isinstance(x, dict):
        if isinstance(x.get("Path"), str):
            yield x
        for v in x.values():
            yield from _kontakte(v)
    elif isinstance(x, list):
        for v in x:
            yield from _kontakte(v)


def geraete_je_proxy(ul_dump: object, wg_ips: dict[str, int]) -> dict[int, int]:
    """Anmeldungen je Standort: Kontakte, deren erster Path-Eintrag über die Tunneladresse des Proxys läuft.
    wg_ips: Tunneladresse -> Standort-ID."""
    zaehler: dict[int, int] = {}
    try:
        for k in _kontakte(ul_dump):
            m = RE_PFAD_HOST.search(k["Path"].split(",")[0])
            if m and m.group(1) in wg_ips:
                sid = wg_ips[m.group(1)]
                zaehler[sid] = zaehler.get(sid, 0) + 1
    except (TypeError, AttributeError, RecursionError):
        return {}
    return zaehler


def kamailio_ul_dump(url: str) -> object | None:
    """JSON-RPC ul.dump an Kamailio; jeder Fehler ergibt None (Geräte dann unbekannt)"""
    body = json.dumps({"jsonrpc": "2.0", "method": "ul.dump", "id": 1}).encode()
    try:
        req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:     # nur das Docker-Netz, keine Umleitung nötig
            j = json.loads(r.read(20_000_000))
    except (OSError, ValueError):
        return None
    return j.get("result") if isinstance(j, dict) and "error" not in j else None


def rpc_url() -> str:
    return os.environ.get("KAMAILIO_RPC_URL", "").strip() or f"http://{os.environ.get('HOST_IP', '') or os.environ.get('VM_HOST_IP', '127.0.0.1')}:5069/RPC"


def alter(zuletzt: str | None, jetzt: float) -> float | None:
    """Sekunden seit dem Zeitstempel „JJJJ-MM-TT HH:MM:SS“ (Ortszeit, wie standort_proxy._jetzt)"""
    if not zuletzt:
        return None
    try:
        return jetzt - time.mktime(time.strptime(zuletzt, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def bewerten(standorte: list[dict], wg: dict | None, geraete: dict[int, int] | None, notruf: dict[int, bool],
             jetzt: float) -> list[dict]:
    """Eine Zeile je Standort mit Proxy. geraete None = Kamailio nicht befragbar."""
    aus = []
    for s in standorte:
        if not s.get("proxy"):
            continue
        sid = s["id"]
        hs = None
        if wg is None:
            tunnel = "unbekannt"
        else:
            roh = wg["peers"].get(s.get("wg_pub") or "")
            hs = jetzt - roh if isinstance(roh, (int, float)) and not isinstance(roh, bool) and roh > 0 else None
            tunnel = "ok" if hs is not None and hs < TUNNEL_GESUND else "weg"
        a = alter(s.get("zuletzt"), jetzt)
        abruf = "nie" if a is None else "ok" if a < ABRUF_GESUND else "alt"
        aus.append({"id": sid, "name": s.get("name", ""), "tunnel": tunnel, "handshake": hs, "abruf": abruf,
                    "zuletzt": s.get("zuletzt") or None,
                    "geraete": None if geraete is None else geraete.get(sid, 0),
                    "notruf": bool(notruf.get(sid))})
    return aus


def zustand(an, datadir: Path, jetzt: float) -> list[dict]:
    """Alle Daten holen und bewerten (cme-web: Karte, Statusseite, Wache)"""
    import standort_proxy
    d = an.daten(klartext=True)
    proxys = [s for s in d.standorte if s.get("proxy")]
    if not proxys:
        return []
    dump = kamailio_ul_dump(rpc_url())
    geraete = None if dump is None else geraete_je_proxy(
        dump, {s["wg_ip"]: s["id"] for s in proxys if s.get("wg_ip")})
    notruf = {s["id"]: standort_proxy.daten(s["id"], d)["notruf"] is not None for s in proxys}
    return bewerten(d.standorte, wg_status(datadir, jetzt), geraete, notruf, jetzt)


class Wache:
    """Eine Mail je Tunnelausfall, sobald er AUSFALL_MELDEN Sekunden dauert"""

    def __init__(self, db, an, datadir: Path, senden=send_mail):
        self.db, self.an, self.datadir, self.senden = db, an, Path(datadir), senden
        self._lock = threading.Lock()
        self._seit: dict[int, float] = {}
        self._gemeldet: set[int] = set()

    def ausfall_seit(self, sid: int) -> float | None:
        with self._lock:
            return self._seit.get(sid)

    def pruefen(self, jetzt: float) -> None:
        zeilen = zustand(self.an, self.datadir, jetzt)
        faellig = []
        with self._lock:
            da = {z["id"] for z in zeilen}
            for sid in [k for k in self._seit if k not in da]:     # entkoppelt
                self._seit.pop(sid), self._gemeldet.discard(sid)
            for z in zeilen:
                sid = z["id"]
                if z["tunnel"] == "ok":
                    self._seit.pop(sid, None)
                    self._gemeldet.discard(sid)
                    continue
                seit = self._seit.setdefault(sid, jetzt)
                if sid not in self._gemeldet and jetzt - seit >= AUSFALL_MELDEN:
                    faellig.append((z, seit))
        for z, seit in faellig:
            if self._melden(z, seit):
                with self._lock:
                    self._gemeldet.add(z["id"])

    def _melden(self, z: dict, seit: float) -> bool:
        """Wahr, wenn die Mail hinausging; ohne SMTP oder Empfänger still nichts (nächster Takt versucht es erneut)"""
        if not os.environ.get("VM_SMTP_HOST", "").strip() or not os.environ.get("VM_SMTP_USER", "").strip():
            return False
        an = push_zentrale.empfaenger(self.db)
        if not an:
            return False
        folge = ("Telefone dort im Notbetrieb: nur interne Anrufe und Notruf über die Leitung vor Ort."
                 if z["notruf"] else "Telefone dort im Notbetrieb: nur interne Anrufe, kein Notruf.")
        text = f"Der Tunnel zum Standort {z['name']} ist seit {time.strftime('%d.%m.%Y %H:%M', time.localtime(seit))} unterbrochen.\n\n{folge}\n"
        try:
            self.senden([an], f"Standort {z['name']}: Tunnel unterbrochen", text)
        except Exception as e:      # SMTP weg: beim nächsten Takt noch einmal
            log.warning("Mail zum Tunnelausfall nicht gesendet: %s", e)
            return False
        log.info("Tunnelausfall von Standort %s per Mail gemeldet", z["id"])
        return True

    def starten(self) -> None:
        threading.Thread(target=self._schleife, name="standort-status", daemon=True).start()

    def _schleife(self) -> None:
        while True:
            try:
                self.pruefen(time.time())
            except Exception:
                log.exception("Überwachung der Standort-Proxys")
            time.sleep(TAKT)


def register(app, an, db, datadir: Path, demo: bool) -> Wache:
    """GET /api/anlage/standorte/status; Wache nur außerhalb der Demo"""
    from flask import jsonify
    wache = Wache(db, an, datadir)
    app.config["STANDORT_WACHE"] = wache

    @app.get("/api/anlage/standorte/status")
    def standorte_status():
        zeilen = zustand(an, datadir, time.time())
        for z in zeilen:
            z["seit"] = wache.ausfall_seit(z["id"])
        return jsonify(ok=True, standorte=zeilen)

    if not demo:
        wache.starten()
    return wache
