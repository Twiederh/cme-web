"""
standort_proxy.py - Proxy-Daten je Standort (Betrieb ohne CME, Standort-Proxy)

Ein Standort kann einen Kamailio-Proxy mit WireGuard-Tunnel zur Zentrale haben. Hier liegen die Daten dafür:
Tunneladresse, öffentlicher Schlüssel und Token des Proxys (nur der Hash), die Peer-Liste für den Dienst wg, die
Datei standorte für Kamailio und der Abruf, mit dem der Proxy alle 60 s Notruf-Zugang und Nummernformate holt.

Nummernregeln gibt es nur in waehlplan.py (format_nummer, e164) und im Kontext format der extensions.conf; hier
wird nichts neu erfunden. 110 und 112 wählt der Wählplan so, wie sie ankommen (kein Format), nur der Absender wird
im Format der Notrufleitung geschrieben.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path

from flask import jsonify, request

import waehlplan

ZENTRALE_ADRESSE = 1                       # Zentrale = <WG_NETZ>.1, Standorte ab .2
NOTRUFE = ("110", "112")


def _netz() -> str:
    return os.environ.get("WG_NETZ", "").strip() or "10.99.0"


def _jetzt() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _schluessel_ok(wg_pub: object) -> bool:
    """WireGuard-Schlüssel: 32 Byte Base64 (44 Zeichen mit Füllzeichen)"""
    if not isinstance(wg_pub, str) or len(wg_pub) != 44 or not wg_pub.endswith("=") or wg_pub[-2] not in "AEIMQUYcgkosw048":
        return False
    try:
        return len(base64.b64decode(wg_pub, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


class TunnelNichtBereit(RuntimeError):
    """Der Dienst wg der Zentrale hat seinen Schlüssel noch nicht geschrieben"""


def zentrale_pub() -> str:
    """Öffentlicher Schlüssel der Zentrale: schreibt der Dienst wg beim ersten Start (leer, solange es ihn nicht gibt)"""
    datei = Path(os.environ.get("WG_ZENTRALE_PUB", "").strip()
                 or Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "wg" / "zentrale.pub")
    try:
        return datei.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def einrichten(conn, standort_id: int, wg_pub: str) -> dict:
    """Proxy für den Standort einrichten (oder neu koppeln: neuer Schlüssel und Token, gleiche Tunneladresse)"""
    if not _schluessel_ok(wg_pub):
        raise ValueError("Ungültiger WireGuard-Schlüssel.")
    pub = zentrale_pub()
    if not pub:
        raise TunnelNichtBereit("Tunnel der Zentrale noch nicht bereit (Dienst wg läuft nicht oder startet noch).")
    conn.execute("BEGIN IMMEDIATE")
    try:
        zeile = conn.execute("SELECT id, proxy, wg_ip FROM standort WHERE id = ?", (standort_id,)).fetchone()
        if zeile is None:
            raise KeyError(f"Den Standort {standort_id} gibt es nicht.")
        wg_ip = zeile["wg_ip"] if zeile["proxy"] and zeile["wg_ip"] else None
        if wg_ip is None:
            belegt = {r["wg_ip"] for r in conn.execute("SELECT wg_ip FROM standort WHERE proxy = 1 AND id != ?", (standort_id,))}
            wg_ip = next((a for n in range(ZENTRALE_ADRESSE + 1, 255) if (a := f"{_netz()}.{n}") not in belegt), None)
            if wg_ip is None:
                raise ValueError("Keine Tunneladresse mehr frei.")
        token = secrets.token_hex(32)
        conn.execute("UPDATE standort SET proxy = 1, wg_ip = ?, wg_pub = ?, token_hash = ?, gekoppelt = ?, zuletzt = NULL WHERE id = ?",
                     (wg_ip, wg_pub, _hash(token), _jetzt(), standort_id))
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return {"wg_ip": wg_ip, "token": token, "zentrale_pub": pub,
            "zentrale_wg_ip": f"{_netz()}.{ZENTRALE_ADRESSE}", "sip_domain": os.environ.get("SIP_DOMAIN", "").strip()}


def entkoppeln(conn, standort_id: int) -> None:
    conn.execute("UPDATE standort SET proxy = 0, wg_ip = NULL, wg_pub = NULL, token_hash = NULL, gekoppelt = NULL, zuletzt = NULL "
                 "WHERE id = ?", (standort_id,))


def zu_token(conn, token: str) -> int | None:
    """Standort-ID zum Token. Verglichen werden die Hashes in gleichbleibender Zeit, über alle Proxys."""
    if not isinstance(token, str) or not token:
        return None
    gesucht, gefunden = _hash(token), None
    for r in conn.execute("SELECT id, token_hash FROM standort WHERE proxy = 1 AND token_hash IS NOT NULL"):
        if hmac.compare_digest(r["token_hash"], gesucht):
            gefunden = r["id"]
    return gefunden


def daten(conn, standort_id: int, d) -> dict:
    """Antwort des Abrufs. d = Anlagendaten mit Klartext-Kennwörtern (AsteriskAnlage.daten(klartext=True))."""
    ort = next((s for s in d.standorte if s["id"] == standort_id), None)
    if ort is None:
        raise KeyError(standort_id)
    ziele = [*NOTRUFE, *([t] if (t := os.environ.get("NOTRUF_TEST", "").strip()) and t not in NOTRUFE else [])]
    leitung = next((l for l in d.leitungen if l["id"] == ort["notruf_leitung"]), None)
    notruf, absender = None, {}
    # Nur eine Leitung vor Ort, die der Proxy über TCP/UDP ins LAN erreicht (kein TLS), und nur mit lesbarem Kennwort
    if leitung and leitung["standort"] == standort_id and leitung["transport"] != "tls":
        notruf = {"host": leitung["host"], "port": leitung["port"], "transport": leitung["transport"],
                  "benutzer": leitung["benutzer"], "kennwort": leitung.get("kennwort") or "",
                  "ziele": {z: z for z in ziele}}                      # wie im Kontext notruf: EXTEN unverändert
        nummern = {r["e164"]: r["leitung"] for r in d.rufnummern}
        erste = next((r["e164"] for r in d.rufnummern if r["leitung"] == leitung["id"]), "")
        # Absender für Geräte eines Anschlusses eines anderen Standorts, die hier stehen (wie der Kontext notruf
        # ohne eigene Nummer auf der Notrufleitung: L_NR der Leitung)
        notruf["standard"] = waehlplan.format_nummer(leitung["format"], erste) if erste else ""
        for a in d.anschluesse:
            if a["standort"] != standort_id:
                continue
            # wie der Kontext notruf: die eigene Nummer, wenn die Notrufleitung die des Anschlusses ist, sonst L_NR der Leitung
            nr = a["abgehend"] if a["abgehend"] and nummern.get(a["abgehend"]) == leitung["id"] else erste
            absender[a["nummer"]] = waehlplan.format_nummer(leitung["format"], nr) if nr else ""
    return {"notruf": notruf, "absender": absender, "sip_domain": os.environ.get("SIP_DOMAIN", "").strip(),
            "image_tag": os.environ.get("IMAGE_TAG", "").strip()}


def peers_conf(conn, wg_netz: str) -> str:
    """[Peer]-Abschnitte für WireGuard: nur die Tunneladresse des Standorts, kein anderes Netz"""
    out = []
    for r in conn.execute("SELECT id, wg_ip, wg_pub FROM standort WHERE proxy = 1 AND wg_ip IS NOT NULL AND wg_pub IS NOT NULL ORDER BY id"):
        if not re.fullmatch(re.escape(wg_netz) + r"\.[0-9]{1,3}", r["wg_ip"]):
            continue
        out.append(f"[Peer]\n# Standort {r['id']}\nPublicKey = {r['wg_pub']}\nAllowedIPs = {r['wg_ip']}/32\n")
    return "\n".join(out)


def kamailio_standorte(conn) -> str:
    """Zeilen "<id> <wg_ip>", Datei standorte neben sip-aliases"""
    return "".join(f"{r['id']} {r['wg_ip']}\n"
                   for r in conn.execute("SELECT id, wg_ip FROM standort WHERE proxy = 1 AND wg_ip IS NOT NULL ORDER BY id"))


def _schreiben(pfad: Path, text: str, rechte: int) -> bool:
    """Atomar; False, wenn der Inhalt schon so dasteht"""
    try:
        if pfad.read_text(encoding="utf-8") == text and pfad.stat().st_mode & 0o777 == rechte:
            return False
    except OSError:
        pass
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name(f".{pfad.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte), "w", encoding="utf-8") as f:
        f.write(text)
    tmp.replace(pfad)
    return True


def dateien_schreiben(conn, datadir: Path) -> None:
    """standorte (für Kamailio) und wg/peers.conf (für den Dienst wg, 0600)"""
    _schreiben(datadir / "standorte", kamailio_standorte(conn), 0o644)
    _schreiben(datadir / "wg" / "peers.conf", peers_conf(conn, _netz()), 0o600)


def register(app, an) -> None:
    """Routen; nur im Betrieb ohne CME (anlage_asterisk.register)"""
    datadir = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))

    def schreiben() -> None:
        try:
            dateien_schreiben(an.db.anlage(), datadir)
        except OSError as e:
            print(f"Standort-Proxy: Dateien nicht beschreibbar ({e})", flush=True)

    schreiben()
    an.standort_proxy_schreiben = schreiben

    @app.post("/api/anlage/standort/<int:sid>/proxy")
    def proxy_einrichten(sid):
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            return jsonify(ok=False, error="Ungültige Anfrage."), 400
        try:
            with an.lock:
                antwort = einrichten(an.db.anlage(), sid, b.get("wg_pub"))
        except KeyError as e:
            return jsonify(ok=False, error=str(e.args[0])), 404
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except TunnelNichtBereit as e:
            return jsonify(ok=False, error=str(e)), 503
        schreiben()
        return jsonify(ok=True, **antwort), 200, {"Cache-Control": "no-store"}

    @app.delete("/api/anlage/standort/<int:sid>/proxy")
    def proxy_entkoppeln(sid):
        with an.lock:
            entkoppeln(an.db.anlage(), sid)
        schreiben()
        return jsonify(ok=True)

    @app.get("/client/v1/standort/daten")
    def standort_daten():
        kopf = request.headers.get("Authorization", "")
        c = an.db.anlage()
        sid = zu_token(c, kopf[7:].strip()) if kopf[:7].lower() == "bearer " else None
        if sid is None:
            return jsonify(ok=False, error="Token fehlt oder ist falsch."), 401
        c.execute("UPDATE standort SET zuletzt = ? WHERE id = ?", (_jetzt(), sid))
        return jsonify(ok=True, **daten(c, sid, an.daten(klartext=True))), 200, {"Cache-Control": "no-store"}
