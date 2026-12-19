"""Zentraler Push-Dienst (RELAY_ROLLE=zentral).

Installationen ohne eigenen APNs-Schlüssel schicken ihre Pushes hierher; der Dienst schickt sie mit dem eigenen
APNs-Schlüssel weiter. Jede Installation hat einen eigenen Schlüssel (`cpz1.<id>.<geheim>`), gespeichert wird nur
sein SHA-256. Je Installation gilt ein Mengenlimit; ein Geräte-Token gehört der Installation, die ihn zuerst erfolgreich
zustellt (bis zur Abmeldung, 90 Tage ohne Push oder Sperre der Installation).

Endpunkte (Authorization: Bearer <Schlüssel>)
  POST /v1/push       {"art": "voip"|"alert"|"background", "token", "umgebung", "wechseln", "call" | "payload", "collapse"}
                      {"art": "fcm", "token", "data": {Text: Text}}   Android, über den FCM-Schlüssel des Dienstes
  POST /v1/abmelden   {"token"}
  GET  /v1/ich        {"id", "name"}
  POST /v1/erreichbar Körper leer; prüft TCP-Ports (80, 443, 5060, 5061) der Adresse des Aufrufers → {"ip", "ports"}
  GET  /health        ohne Anmeldung
Dazu die Verwaltung im Browser (Pocket ID), siehe oberflaeche.py.

Dateien in RELAY_DATA_DIR: installationen.json (Kommandozeile und Dienst), tokens.json (nur der Dienst).
Kommandozeile: python3 relay.py installation neu <name> | sperren <id> | liste

Im Protokoll stehen nur ID der Installation, die ersten 8 Zeichen des Tokens und Status, nie Namen oder Nummern.
"""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from aiohttp import web

import fehlversuche
import oberflaeche

log = logging.getLogger("zentrale")

# immer mit fullmatch: "$" ließe ein abschließendes "\n" durch
SCHLUESSEL_RE = re.compile(r"cpz1\.([0-9a-f]{8})\.([A-Za-z0-9_-]{43})")
TOKEN_RE = re.compile(r"[0-9a-fA-F]{64,200}")
# FCM-Token (Android), Groß-/Kleinschreibung zählt; immer mit ":", damit nie mit einem APNs-Token zu verwechseln
FCM_TOKEN_RE = re.compile(r"(?=[^:]*:)[A-Za-z0-9_:\-]{32,400}")
FCM_FELD_RE = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_DUMMY_HASH = "0" * 64
MAX_ANFRAGE = 8 * 1024
MAX_PAYLOAD = 4096
CALL_TEXT = {"call-id": 200, "uuid": 80, "enc": 1024, "from-uri": 200, "display-name": 200}
CALL_BOOL = ("video", "cancel")
FELDER = {"art", "token", "umgebung", "wechseln", "call", "payload", "collapse", "data"}
BERUEHRT_TAKT = 60
SPEICHER_TAKT = 30
ERREICHBAR_PORTS = (80, 443, 5060, 5061)
ERREICHBAR_PAUSE = 60


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _schreiben(pfad: Path, daten) -> None:
    """Atomar (tmp + replace), nur für den Besitzer lesbar."""
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name(pfad.name + ".%d.tmp" % os.getpid())
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(daten, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    tmp.replace(pfad)


# ---------------------------------------------------------------------------
# Installationen
# ---------------------------------------------------------------------------


class Installationen:
    """`installationen.json` {id: {"name", "hash", "angelegt", "zuletzt", "gesperrt"}}.

    Kommandozeile und Dienst schreiben beide: jede Änderung liest die Datei unter einer Sperre frisch ein
    (keine Installation geht verloren); gelesen wird neu, sobald sich die Datei geändert hat."""

    def __init__(self, pfad: Path):
        self.pfad = Path(pfad)
        self._stand = None
        self._kaputt = None                         # Kennung der zuletzt unlesbaren Fassung (nur einmal melden)
        self._daten: dict[str, dict] = {}
        self._zuletzt: dict[str, float] = {}       # noch nicht geschrieben
        self._geschrieben: dict[str, float] = {}

    def _kennung(self):
        try:
            st = self.pfad.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_ino, st.st_size)

    def _lesen(self) -> dict[str, dict]:
        try:
            roh = json.loads(self.pfad.read_text())
        except FileNotFoundError:
            return {}
        return roh if isinstance(roh, dict) else {}

    def _laden(self) -> dict[str, dict]:
        kennung = self._kennung()
        if kennung != self._stand:
            try:
                self._daten = self._lesen()
                self._stand = kennung
            except (OSError, ValueError) as e:
                if kennung != self._kaputt:    # alter Stand bleibt; je kaputter Fassung eine Meldung
                    log.error("%s unlesbar: %s", self.pfad, e)
                    self._kaputt = kennung
        return self._daten

    @contextmanager
    def _aendern(self, warten: bool = True):
        """Ändern unter Sperre; mit warten=False wirft eine belegte Sperre BlockingIOError."""
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        with open(self.pfad.with_name(self.pfad.name + ".lock"), "a") as sperre:
            fcntl.flock(sperre, fcntl.LOCK_EX if warten else fcntl.LOCK_EX | fcntl.LOCK_NB)
            daten = self._lesen()
            yield daten
            _schreiben(self.pfad, daten)
            self._daten, self._stand = daten, self._kennung()

    def neu(self, name: str) -> tuple[str, str]:
        name = (name or "").strip()
        if not name or len(name) > 100:
            raise ValueError("Name fehlt oder ist zu lang (höchstens 100 Zeichen).")
        with self._aendern() as daten:
            id_ = secrets.token_hex(4)
            while id_ in daten:
                id_ = secrets.token_hex(4)
            schluessel = f"cpz1.{id_}.{secrets.token_urlsafe(32)}"
            daten[id_] = {"name": name, "hash": _hash(schluessel), "angelegt": int(time.time()),
                          "zuletzt": None, "gesperrt": False}
        return id_, schluessel

    def sperren(self, id_: str) -> bool:
        with self._aendern() as daten:
            if id_ not in daten:
                return False
            daten[id_]["gesperrt"] = True
        return True

    def liste(self) -> list[dict]:
        daten = self._laden()
        return [{"id": i, "name": e.get("name", ""), "angelegt": e.get("angelegt"),
                 "zuletzt": max(e.get("zuletzt") or 0, self._zuletzt.get(i, 0)) or None,
                 "gesperrt": bool(e.get("gesperrt"))} for i, e in sorted(daten.items())]

    def eintrag(self, id_: str) -> dict | None:
        return self._laden().get(id_)

    def pruefen(self, schluessel: str) -> str | None:
        m = SCHLUESSEL_RE.fullmatch(schluessel or "")
        if not m:
            return None
        e = self._laden().get(m.group(1))
        # immer hashen und vergleichen, auch bei unbekannter oder gesperrter ID (gleiche Laufzeit)
        soll = str(e.get("hash", "")) if e and not e.get("gesperrt") else _DUMMY_HASH
        if not hmac.compare_digest(soll, _hash(schluessel)) or soll == _DUMMY_HASH:
            return None
        return m.group(1)

    def gesperrt(self, id_: str) -> bool:
        """Gesperrt oder unbekannt."""
        e = self._laden().get(id_)
        return not e or bool(e.get("gesperrt"))

    def beruehrt(self, id_: str, jetzt: float) -> None:
        """Letzte Benutzung merken; in die Datei höchstens alle 60 s je Installation."""
        self._zuletzt[id_] = jetzt
        if jetzt - self._geschrieben.get(id_, -math.inf) < BERUEHRT_TAKT:
            return
        try:
            with self._aendern(warten=False) as daten:
                for i, t in self._zuletzt.items():
                    if i in daten and t > (daten[i].get("zuletzt") or 0):
                        daten[i]["zuletzt"] = int(t)
            self._geschrieben[id_] = jetzt
        except BlockingIOError:
            pass    # Kommandozeile ändert gerade: nicht im Event-Loop warten, beim nächsten Mal schreiben
        except (OSError, ValueError) as e:
            log.warning("installationen.json nicht schreibbar: %s", e)


# ---------------------------------------------------------------------------
# Mengenlimit
# ---------------------------------------------------------------------------


class Mengenlimit:
    """Höchstens `pro_minute` Anfragen je Installation in jeder gleitenden Minute."""

    def __init__(self, pro_minute: int):
        self.pro_minute = pro_minute
        self._zeiten: dict[str, deque] = {}

    def erlaubt(self, id_: str, jetzt: float) -> tuple[bool, int]:
        q = self._zeiten.setdefault(id_, deque())
        while q and q[0] <= jetzt - 60:
            q.popleft()
        if len(q) >= self.pro_minute:
            return False, max(1, math.ceil(q[0] + 60 - jetzt))
        q.append(jetzt)
        return True, 0


# ---------------------------------------------------------------------------
# Token-Besitz
# ---------------------------------------------------------------------------


class TokenBesitz:
    """`tokens.json` {sha256(token): {"id", "zuletzt"}}. Schreibt nur der Dienst."""

    def __init__(self, pfad: Path, tage: int, inst: Installationen):
        self.pfad = Path(pfad)
        self.frist = tage * 86400
        self.inst = inst
        self._geaendert = False
        self._gespeichert = 0.0
        try:
            roh = json.loads(self.pfad.read_text())
            self._daten: dict[str, dict] = roh if isinstance(roh, dict) else {}
        except FileNotFoundError:
            self._daten = {}
        except (OSError, ValueError) as e:
            log.error("%s unlesbar, Token-Besitz beginnt leer: %s", self.pfad, e)
            self._daten = {}

    def _gueltig(self, e: dict, jetzt: float) -> bool:
        return jetzt - float(e.get("zuletzt", 0)) <= self.frist and not self.inst.gesperrt(e.get("id", ""))

    def pruefen(self, id_: str, token: str, jetzt: float) -> bool:
        """Darf id_ den Token benutzen (frei, abgelaufen, Besitzer gesperrt oder eigener)? Ändert nichts."""
        e = self._daten.get(_hash(token.lower()))
        return not (e and e.get("id") != id_ and self._gueltig(e, jetzt))

    def beanspruchen(self, id_: str, token: str, jetzt: float) -> bool:
        """Nach einer Zustellung (APNs 200): Besitz übernehmen bzw. `zuletzt` auffrischen.
        Erst hier, damit abgelehnte (z. B. zufällige) Tokens nie gespeichert werden."""
        if not self.pruefen(id_, token, jetzt):
            return False    # inzwischen von einer anderen Installation beansprucht
        self._daten[_hash(token.lower())] = {"id": id_, "zuletzt": int(jetzt)}
        self._geaendert = True
        return True

    def anzahl(self) -> dict[str, int]:
        """Geräte-Tokens je Installation"""
        n: dict[str, int] = {}
        jetzt = time.time()
        for e in self._daten.values():
            if self._gueltig(e, jetzt):
                n[e["id"]] = n.get(e["id"], 0) + 1
        return n

    def vergessen(self, id_: str, token: str) -> None:
        """APNs meldet den Token als ungültig (410 Unregistered): Eintrag des Besitzers löschen."""
        h = _hash(token.lower())
        if (self._daten.get(h) or {}).get("id") == id_:
            del self._daten[h]
            self._geaendert = True

    def abmelden(self, id_: str, token: str, jetzt: float | None = None) -> bool | None:
        h = _hash(token.lower())
        e = self._daten.get(h)
        if not e:
            return False
        if e.get("id") != id_:
            return None if self._gueltig(e, time.time() if jetzt is None else jetzt) else False
        del self._daten[h]
        self._geaendert = True
        return True

    def speichern(self, sofort: bool = False) -> None:
        """Höchstens alle 30 s (sofort: beim Beenden). Abgelaufene Einträge fallen dabei weg."""
        jetzt = time.time()
        if not self._geaendert or (not sofort and jetzt - self._gespeichert < SPEICHER_TAKT):
            return
        self._daten = {h: e for h, e in self._daten.items() if jetzt - float(e.get("zuletzt", 0)) <= self.frist}
        try:
            _schreiben(self.pfad, self._daten)
            self._geaendert, self._gespeichert = False, jetzt
        except OSError as e:
            log.warning("tokens.json nicht schreibbar: %s", e)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Anfragefehler(ValueError):
    pass


def _token(wert) -> str:
    if not isinstance(wert, str) or not TOKEN_RE.fullmatch(wert):
        raise Anfragefehler("token: 64–200 Hex-Zeichen erwartet")
    return wert.lower()


def _fcm_token(wert) -> str:
    if not isinstance(wert, str) or not FCM_TOKEN_RE.fullmatch(wert):
        raise Anfragefehler("token: FCM-Token erwartet")
    return wert


def _pruefe_fcm(body: dict) -> dict:
    if set(body) - {"art", "token", "data"}:
        raise Anfragefehler("fcm: nur art, token und data")
    data = body.get("data")
    if not isinstance(data, dict) or not data:
        raise Anfragefehler("data fehlt")
    if not all(FCM_FELD_RE.fullmatch(k) and isinstance(v, str) for k, v in data.items()):
        raise Anfragefehler("data: nur Texte erwartet")
    if len(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")) > MAX_PAYLOAD:
        raise Anfragefehler(f"data: höchstens {MAX_PAYLOAD} Byte")
    return {"art": "fcm", "token": _fcm_token(body.get("token")), "data": data, "sandbox": False, "wechseln": False}


def pruefe_push(body) -> dict:
    """Prüft die Anfrage an /v1/push; wirft Anfragefehler mit einer kurzen Begründung."""
    if not isinstance(body, dict):
        raise Anfragefehler("JSON-Objekt erwartet")
    if fremd := set(body) - FELDER:     # Namen nicht wiedergeben (Protokoll): nur die Anzahl
        raise Anfragefehler(f"{len(fremd)} unbekannte(s) Feld(er)")
    art = body.get("art")
    if art == "fcm":
        return _pruefe_fcm(body)
    if art not in ("voip", "alert", "background"):
        raise Anfragefehler("art: voip, alert, background oder fcm")
    if "data" in body:
        raise Anfragefehler("data: nur bei fcm")
    umgebung = body.get("umgebung", "prod")
    if umgebung not in ("prod", "sandbox"):
        raise Anfragefehler("umgebung: prod oder sandbox")
    wechseln = body.get("wechseln", False)
    if not isinstance(wechseln, bool):
        raise Anfragefehler("wechseln: true oder false")
    ergebnis = {"art": art, "token": _token(body.get("token")), "sandbox": umgebung == "sandbox",
                "wechseln": wechseln}
    if art == "voip":
        call = body.get("call")
        if not isinstance(call, dict):
            raise Anfragefehler("call fehlt")
        if fremd := set(call) - set(CALL_TEXT) - set(CALL_BOOL):
            raise Anfragefehler(f"call: {len(fremd)} unbekannte(s) Feld(er)")
        for k, laenge in CALL_TEXT.items():
            if k in call and (not isinstance(call[k], str) or len(call[k]) > laenge):
                raise Anfragefehler(f"call.{k}: Text bis {laenge} Zeichen")
        for k in CALL_BOOL:
            if k in call and not isinstance(call[k], bool):
                raise Anfragefehler(f"call.{k}: true oder false")
        if not call.get("call-id"):
            raise Anfragefehler("call.call-id fehlt")
        ergebnis["call"] = dict(call)
    else:
        payload = body.get("payload")
        if not isinstance(payload, dict):
            raise Anfragefehler("payload fehlt")
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_PAYLOAD:
            raise Anfragefehler(f"payload: höchstens {MAX_PAYLOAD} Byte")
        collapse = body.get("collapse", "")
        if not isinstance(collapse, str) or len(collapse) > 64:
            raise Anfragefehler("collapse: Text bis 64 Zeichen")
        ergebnis.update(payload=payload, collapse=collapse)
    return ergebnis


def _ip(text: str):
    """IPv4/IPv6-Adresse, ::ffff:a.b.c.d als IPv4; sonst None."""
    try:
        adresse = ipaddress.ip_address((text or "").strip())
    except ValueError:
        return None
    return adresse.ipv4_mapped or adresse if adresse.version == 6 else adresse


def aufrufer_ip(request: web.Request, proxy_netze: list) -> str:
    """Adresse des Aufrufers. `X-Forwarded-For` gilt nur, wenn die Verbindung aus `proxy_netze` kommt: von rechts
    nach links werden alle Einträge aus `proxy_netze` übersprungen (weitere Proxys davor, etwa NPM vor Traefik), der
    erste Eintrag außerhalb ist der Aufrufer. Ist er keine Adresse oder loopback, link-local, multicast, unspecified
    oder reserviert, oder liegen alle Einträge in `proxy_netze`, gilt die Adresse der Verbindung."""
    remote = request.remote or ""
    adresse = _ip(remote)
    if adresse is None:
        return remote
    try:
        netze = [ipaddress.ip_network(n, strict=False) for n in proxy_netze]
    except ValueError:
        netze = []
    if any(adresse in n for n in netze):
        eintraege = [e.strip() for e in request.headers.get("X-Forwarded-For", "").split(",") if e.strip()]
        for eintrag in reversed(eintraege):
            xff = _ip(eintrag)
            if xff is None:
                break
            if any(xff in n for n in netze):
                continue
            if not (xff.is_loopback or xff.is_link_local or xff.is_multicast or xff.is_unspecified or xff.is_reserved):
                return str(xff)
            break
    return str(adresse)


async def pruefe_ports(ip: str, ports: tuple, zeitlimit: float = 3.0) -> dict:
    """Versucht gleichzeitig eine TCP-Verbindung zu jedem Port; nur zu `ip`, sonst nichts."""
    async def eins(port: int) -> bool:
        try:
            _, schreiber = await asyncio.wait_for(asyncio.open_connection(ip, port), zeitlimit)
        except (OSError, asyncio.TimeoutError):
            return False
        schreiber.close()
        try:
            await schreiber.wait_closed()
        except OSError:
            pass
        return True
    ergebnis = await asyncio.gather(*(eins(p) for p in ports))
    return dict(zip(ports, ergebnis))


def build_zentrale_app(cfg, apns, inst: Installationen, limit: Mengenlimit, besitz: TokenBesitz,
                       uhr: Callable[[], float] = time.time, ports: tuple = ERREICHBAR_PORTS,
                       fcm=None) -> web.Application:
    app = web.Application(client_max_size=MAX_ANFRAGE)

    def fehler(code: int, **inhalt) -> web.Response:
        return web.json_response(inhalt, status=code)

    fehl = fehlversuche.Fehlversuche(Path(os.getenv("RELAY_F2B_DATEI"))) if os.getenv("RELAY_F2B_DATEI") else None

    def fehlversuch(request: web.Request, grund: str, geheimnis: str = "") -> None:
        if fehl:
            fehl.melden(grund, aufrufer_ip(request, cfg.proxy_netze), geheimnis)

    def anmelden(request: web.Request) -> str | None:
        kopf = request.headers.get("Authorization", "")
        id_ = inst.pruefen(kopf[len("Bearer "):].strip()) if kopf.startswith("Bearer ") else None
        if not id_:
            fehlversuch(request, "falscher Schlüssel", kopf)
        return id_

    async def anfang(request: web.Request) -> tuple[str | None, object, web.Response | None]:
        """Anmeldung, Mengenlimit, JSON lesen – in dieser Reihenfolge."""
        id_ = anmelden(request)
        if not id_:
            return None, None, fehler(401, error="schluessel")
        ok, warte = limit.erlaubt(id_, uhr())
        if not ok:
            log.info("%s: Mengenlimit, %d s", id_, warte)
            return id_, None, web.json_response({"error": "limit"}, status=429, headers={"Retry-After": str(warte)})
        try:
            roh = await request.read()
        except web.HTTPRequestEntityTooLarge:
            return id_, None, fehler(413, error="anfrage", text=f"höchstens {MAX_ANFRAGE} Byte")
        try:
            return id_, json.loads(roh), None
        except ValueError:
            return id_, None, fehler(400, error="anfrage", text="kein gültiges JSON")

    async def push(request: web.Request) -> web.Response:
        id_, body, antwort = await anfang(request)
        if antwort:
            return antwort
        try:
            a = pruefe_push(body)
        except Anfragefehler as e:
            log.info("%s: Anfrage abgelehnt (%s)", id_, e)
            return fehler(400, error="anfrage", text=str(e))
        jetzt = uhr()
        if not besitz.pruefen(id_, a["token"], jetzt):
            log.info("%s: Token %s… gehört einer anderen Installation", id_, a["token"][:8])
            return fehler(403, error="token")
        inst.beruehrt(id_, jetzt)
        if a["art"] == "fcm":
            return await push_fcm(id_, a)
        if not apns.configured:
            log.error("%s: APNs nicht konfiguriert", id_)
            return fehler(503, error="apns nicht konfiguriert")

        async def senden(sandbox: bool) -> tuple[int, str]:
            try:
                if a["art"] == "voip":
                    return await apns.send_voip(a["token"], a["call"], sandbox)
                return await apns.send_app(a["token"], a["payload"], sandbox, a["art"] == "alert", a["collapse"])
            except Exception as e:  # noqa: BLE001 – Netz oder Schlüssel; Antwort an den Aufrufer statt Absturz
                return 0, type(e).__name__

        sandbox = a["sandbox"]
        status, text = await senden(sandbox)
        if status == 400 and "BadDeviceToken" in text and a["wechseln"]:
            sandbox = not sandbox
            status, text = await senden(sandbox)
        log.info("%s: %s an %s… (%s) -> %s", id_, a["art"], a["token"][:8], "sandbox" if sandbox else "prod", status)
        if status == 200:
            besitz.beanspruchen(id_, a["token"], uhr())
            besitz.speichern()
            return web.json_response({"zugestellt": True})
        if status == 410 or "Unregistered" in text:
            besitz.vergessen(id_, a["token"])
            besitz.speichern()
        return fehler(502, error="apns", status=status, body=text[:300])

    async def push_fcm(id_: str, a: dict) -> web.Response:
        if fcm is None or not fcm.configured:
            log.error("%s: FCM nicht konfiguriert", id_)
            return fehler(503, error="fcm nicht konfiguriert")
        try:
            status, text = await fcm.send(a["token"], "", a["data"])
        except Exception as e:  # noqa: BLE001 – Netz oder Schlüssel
            status, text = 0, type(e).__name__
        log.info("%s: fcm an %s… -> %s", id_, a["token"][:8], status)
        if status == 200:
            besitz.beanspruchen(id_, a["token"], uhr())
            besitz.speichern()
            return web.json_response({"zugestellt": True})
        if status == 404 and "UNREGISTERED" in text:
            besitz.vergessen(id_, a["token"])
            besitz.speichern()
        return fehler(502, error="fcm", status=status, body=text[:300])

    async def abmelden(request: web.Request) -> web.Response:
        id_, body, antwort = await anfang(request)
        if antwort:
            return antwort
        try:
            if not isinstance(body, dict) or set(body) != {"token"}:
                raise Anfragefehler("{\"token\"} erwartet")
            roh = body["token"]
            token = _fcm_token(roh) if isinstance(roh, str) and ":" in roh else _token(roh)
        except Anfragefehler as e:
            return fehler(400, error="anfrage", text=str(e))
        ergebnis = besitz.abmelden(id_, token, uhr())
        if ergebnis is None:
            log.info("%s: Abmeldung von %s… abgelehnt (fremd)", id_, token[:8])
            return fehler(403, error="token")
        besitz.speichern()
        log.info("%s: %s… abgemeldet -> %s", id_, token[:8], ergebnis)
        return web.json_response({"abgemeldet": ergebnis})

    async def ich(request: web.Request) -> web.Response:
        id_ = anmelden(request)
        if not id_:
            return fehler(401, error="schluessel")
        return web.json_response({"id": id_, "name": (inst.eintrag(id_) or {}).get("name", "")})

    letzte_pruefung: dict[str, float] = {}

    async def erreichbar(request: web.Request) -> web.Response:
        # nur die Adresse des Aufrufers, nie etwas aus dem Körper (sonst Portscanner im Internet)
        id_ = anmelden(request)
        if not id_:
            return fehler(401, error="schluessel")
        jetzt = uhr()
        warte = ERREICHBAR_PAUSE - (jetzt - letzte_pruefung.get(id_, -math.inf))
        if warte > 0:
            return web.json_response({"error": "limit"}, status=429, headers={"Retry-After": str(math.ceil(warte))})
        ip = aufrufer_ip(request, cfg.proxy_netze)
        if _ip(ip) is None:     # nie einen Nicht-IP-String an open_connection geben
            return fehler(400, error="adresse")
        letzte_pruefung[id_] = jetzt
        offen = await pruefe_ports(ip, ports)
        log.info("%s: Ports geprüft: %s", id_, ",".join(str(p) for p, o in offen.items() if o) or "keiner offen")
        return web.json_response({"ip": ip, "ports": {str(p): o for p, o in offen.items()}})

    async def health(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "apns": apns.configured, "fcm": bool(fcm and fcm.configured),
                                  "rolle": "zentral"})

    async def speicher_schleife(_app: web.Application):
        async def schleife():
            while True:
                await asyncio.sleep(SPEICHER_TAKT)
                besitz.speichern()
        task = asyncio.create_task(schleife())
        yield
        task.cancel()
        besitz.speichern(sofort=True)

    app.cleanup_ctx.append(speicher_schleife)
    app.router.add_post("/v1/push", push)
    app.router.add_post("/v1/abmelden", abmelden)
    app.router.add_get("/v1/ich", ich)
    app.router.add_post("/v1/erreichbar", erreichbar)
    app.router.add_get("/health", health)
    if fcm is not None:
        oberflaeche.einbauen(app, apns, fcm, inst, besitz, cfg.limit_minute, fehlversuch=fehlversuch)
    return app


def leises_protokoll() -> None:
    """httpx schreibt jede Anfrage samt URL (mit vollem Token) auf INFO ins Protokoll – hier nicht."""
    for name in ("httpx", "httpcore", "hpack"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def dienst(cfg, apns, fcm) -> None:
    """Rolle zentral: nur HTTP (kein Local Push, keine Outbox, kein status.json)."""
    leises_protokoll()
    daten = Path(cfg.data_dir)
    inst = Installationen(daten / "installationen.json")
    besitz = TokenBesitz(daten / "tokens.json", cfg.token_tage, inst)
    runner = web.AppRunner(build_zentrale_app(cfg, apns, inst, Mengenlimit(cfg.limit_minute), besitz, fcm=fcm))
    await runner.setup()
    await web.TCPSite(runner, cfg.http_host, cfg.http_port).start()
    log.info("Zentraler Push-Dienst auf %s:%s, %d Installationen", cfg.http_host, cfg.http_port, len(inst.liste()))
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


# ---------------------------------------------------------------------------
# Kommandozeile
# ---------------------------------------------------------------------------

HILFE = "Aufruf: relay.py installation neu <name> | sperren <id> | liste"


def _zeit(t) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "-"


def cli(argv: list[str], cfg) -> int:
    inst = Installationen(Path(cfg.data_dir) / "installationen.json")
    if len(argv) < 2 or argv[0] != "installation":
        print(HILFE)
        return 2
    befehl, rest = argv[1], argv[2:]
    if befehl == "neu" and len(rest) == 1:
        try:
            id_, schluessel = inst.neu(rest[0])
        except ValueError as e:
            print(e)
            return 1
        print(f"Installation {id_} angelegt.")
        print(f"Schlüssel: {schluessel}")
        print("Schlüssel nur jetzt sichtbar – gespeichert ist nur sein Hash.")
        return 0
    if befehl == "sperren" and len(rest) == 1:
        if not inst.sperren(rest[0]):
            print(f"Installation {rest[0]} gibt es nicht.")
            return 1
        print(f"Installation {rest[0]} gesperrt; ihre Geräte-Tokens sind frei.")
        return 0
    if befehl == "liste" and not rest:
        zeilen = [("ID", "Name", "angelegt", "zuletzt", "Zustand")]
        zeilen += [(i["id"], i["name"], _zeit(i["angelegt"]), _zeit(i["zuletzt"]),
                    "gesperrt" if i["gesperrt"] else "aktiv") for i in inst.liste()]
        breiten = [max(len(z[s]) for z in zeilen) for s in range(5)]
        for z in zeilen:
            print("  ".join(w.ljust(b) for w, b in zip(z, breiten)).rstrip())
        return 0
    print(HILFE)
    return 2
