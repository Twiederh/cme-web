"""
standort_proxy.py - Proxy-Daten je Standort (Betrieb ohne CME, Standort-Proxy)

Ein Standort kann einen Kamailio-Proxy mit WireGuard-Tunnel zur Zentrale haben. Hier liegen die Daten dafür:
Tunneladresse, öffentlicher Schlüssel und Token des Proxys (nur der Hash), die Peer-Liste für den Dienst wg, die
Datei standorte für Kamailio und der Abruf, mit dem der Proxy alle 60 s Notruf-Zugang und Nummernformate holt.

Kopplung (T2): Die Karte „Standorte“ erzeugt einen Einmalcode (nur sha256 in der DB, 30 min gültig) und den Befehl
für install.sh --standort; das Skript vor Ort tauscht ihn über POST /client/v1/standort/koppeln gegen Tunneladresse und
Token. Beim ersten Proxy schaltet cme-web STANDORTE=1 über den Dienste-Agenten ein (Auftrag umgebung).

Nummernregeln gibt es nur in waehlplan.py (format_nummer, e164) und im Kontext format der extensions.conf; hier
wird nichts neu erfunden. 110 und 112 wählt der Wählplan so, wie sie ankommen (kein Format), nur der Absender wird
im Format der Notrufleitung geschrieben.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

from flask import jsonify, request

import waehlplan

ZENTRALE_ADRESSE = 1                       # Zentrale = <WG_NETZ>.1, Standorte ab .2
NOTRUFE = ("110", "112")
KOPPLUNG_GUELTIG = 1800                    # Sekunden, die ein Kopplungscode gilt
WG_PORT = 51820
INSTALL_URL = "https://raw.githubusercontent.com/Twiederh/cme-web/{tag}/installation/install.sh"
STANDORTE_EIN = ("Der Tunnel zu Standort-Proxys wird eingeschaltet: Kamailio und rtpengine starten neu, "
                 "laufende Gespräche brechen ab.")
CODE_UNGUELTIG = "Code falsch, abgelaufen oder schon benutzt."
TUNNEL_STARTET = "Tunnel der Zentrale startet noch, bitte gleich erneut versuchen."
_uhr = time.time                           # Tests stellen die Uhr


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


def _einrichten(conn, standort_id: int, wg_pub: str, pub: str) -> dict:
    """Innerhalb einer offenen Transaktion: Adresse vergeben, neuen Token setzen"""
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
    return {"wg_ip": wg_ip, "token": token, "zentrale_pub": pub,
            "zentrale_wg_ip": f"{_netz()}.{ZENTRALE_ADRESSE}", "sip_domain": os.environ.get("SIP_DOMAIN", "").strip()}


def _bereit(wg_pub: object) -> str:
    """Schlüssel prüfen (ValueError) und den Schlüssel der Zentrale liefern (TunnelNichtBereit)"""
    if not _schluessel_ok(wg_pub):
        raise ValueError("Ungültiger WireGuard-Schlüssel.")
    pub = zentrale_pub()
    if not pub:
        raise TunnelNichtBereit("Tunnel der Zentrale noch nicht bereit (Dienst wg läuft nicht oder startet noch).")
    return pub


def _transaktion(conn, arbeit):
    conn.execute("BEGIN IMMEDIATE")
    try:
        aus = arbeit()
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return aus


def einrichten(conn, standort_id: int, wg_pub: str) -> dict:
    """Proxy für den Standort einrichten (oder neu koppeln: neuer Schlüssel und Token, gleiche Tunneladresse)"""
    pub = _bereit(wg_pub)
    return _transaktion(conn, lambda: _einrichten(conn, standort_id, wg_pub, pub))


# ---------------------------------------------------------------- Kopplung mit Einmalcode (T2)

class KopplungUngueltig(Exception):
    """Code unbekannt, abgelaufen oder schon benutzt"""


def kopplung_erzeugen(conn, standort_id: int, jetzt: float) -> tuple[str, float]:
    """Neuen Code für den Standort (ersetzt einen offenen); nur sein sha256 bleibt in der Datenbank"""
    bis = jetzt + KOPPLUNG_GUELTIG
    code = secrets.token_urlsafe(16)
    while code.startswith("-"):              # kein Code mit „-“ vorn: install.sh hielte ihn sonst für eine Option
        code = secrets.token_urlsafe(16)
    if conn.execute("UPDATE standort SET kopplung_hash = ?, kopplung_bis = ? WHERE id = ?",
                    (_hash(code), bis, standort_id)).rowcount == 0:
        raise KeyError(f"Den Standort {standort_id} gibt es nicht.")
    return code, bis


def kopplung_verwerfen(conn, standort_id: int) -> None:
    conn.execute("UPDATE standort SET kopplung_hash = NULL, kopplung_bis = NULL WHERE id = ?", (standort_id,))


def _zu_code(conn, code: object, jetzt: float) -> int:
    """Standort-ID zum gültigen Code; verglichen werden die Hashes in gleichbleibender Zeit, über alle Standorte"""
    if not isinstance(code, str) or not code:
        raise KopplungUngueltig(CODE_UNGUELTIG)
    gesucht, gefunden = _hash(code), None
    for r in conn.execute("SELECT id, kopplung_hash, kopplung_bis FROM standort WHERE kopplung_hash IS NOT NULL"):
        if hmac.compare_digest(r["kopplung_hash"], gesucht) and r["kopplung_bis"] is not None and jetzt < r["kopplung_bis"]:
            gefunden = r["id"]
    if gefunden is None:
        raise KopplungUngueltig(CODE_UNGUELTIG)
    return gefunden


def koppeln(conn, code: str, wg_pub: str, jetzt: float) -> dict:
    """Code gegen Tunneladresse und Token tauschen. Fehler (Schlüssel, Tunnel nicht bereit) lassen den Code gültig;
    verbraucht wird er nur zusammen mit der Einrichtung in einer Transaktion (genau eine Kopplung je Code)."""
    _zu_code(conn, code, jetzt)
    pub = _bereit(wg_pub)

    def arbeit():
        sid = _zu_code(conn, code, jetzt)        # erneut in der Transaktion: ein zweiter Aufruf kann schneller gewesen sein
        kopplung_verwerfen(conn, sid)
        return {**_einrichten(conn, sid, wg_pub, pub), "standort": sid}
    aus = _transaktion(conn, arbeit)
    gw = os.environ.get("SIP_GW_NAME", "").strip()
    return {**aus, "endpunkt": f"{gw}:{WG_PORT}" if gw else "", "zentrale_url": zentrale_url(),
            "image_tag": os.environ.get("IMAGE_TAG", "").strip()}


def zentrale_url() -> str:
    """Öffentliche Adresse der Zentrale für die Proxys (leer ohne SIP_GW_NAME)"""
    gw = os.environ.get("SIP_GW_NAME", "").strip()
    return f"https://{gw}" if gw else ""


def befehl(code: str, zentrale_url: str, image_tag: str) -> str:
    """Befehl für den Rechner am Standort"""
    return (f"curl -fsSL {INSTALL_URL.format(tag=image_tag or 'main')} | "
            f"sudo bash -s -- --standort {code} --zentrale {zentrale_url}")


def voraussetzung() -> str:
    """Warum die Kopplung über die Oberfläche nicht geht (leer = geht)"""
    if not os.environ.get("AGENT_URL", "").strip():
        return "Kopplung braucht die Installation mit Dienste-Agent."
    if not os.environ.get("SIP_GW_NAME", "").strip():
        return "Erst ein Zertifikat ausstellen: Proxys erreichen die Zentrale über ihren öffentlichen Namen."
    return ""


class Sperre:
    """Fehlversuche je Adresse (nur im Speicher): mehr als grenze in fenster Sekunden sperren die Adresse für dauer"""

    def __init__(self, grenze: int = 10, fenster: float = 60, dauer: float = 300):
        self.grenze, self.fenster, self.dauer = grenze, fenster, dauer
        self._fehl: dict[str, list[float]] = {}
        self._bis: dict[str, float] = {}
        self._lock = threading.Lock()

    def gesperrt(self, ip: str, jetzt: float) -> bool:
        with self._lock:
            return self._bis.get(ip, 0) > jetzt

    def rest(self, ip: str, jetzt: float) -> int:
        """Sekunden bis zum Ende der Sperre (für Retry-After)"""
        with self._lock:
            return max(1, math.ceil(self._bis.get(ip, 0) - jetzt))

    def fehlschlag(self, ip: str, jetzt: float) -> None:
        with self._lock:
            # Aufräumen: abgelaufene Sperren und alte Fehlversuche anderer Adressen
            for a in [a for a, b in self._bis.items() if b <= jetzt]:
                del self._bis[a]
            for a in [a for a, l in self._fehl.items() if a != ip and (not l or l[-1] <= jetzt - self.fenster)]:
                del self._fehl[a]
            liste = [z for z in self._fehl.get(ip, []) if z > jetzt - self.fenster] + [jetzt]
            if len(liste) > self.grenze:
                self._bis[ip] = jetzt + self.dauer
                liste = []
            self._fehl[ip] = liste


def _agent():
    """Client des Dienste-Agenten (Tests ersetzen ihn)"""
    import dienste
    return dienste.Client(os.environ.get("AGENT_URL", "").strip(), os.environ.get("AGENT_TOKEN", ""))


def entkoppeln(conn, standort_id: int) -> None:
    """Proxy weg: Token, Schlüssel und Adresse leer, ein offener Kopplungscode verfällt"""
    conn.execute("UPDATE standort SET proxy = 0, wg_ip = NULL, wg_pub = NULL, token_hash = NULL, gekoppelt = NULL, zuletzt = NULL, "
                 "kopplung_hash = NULL, kopplung_bis = NULL WHERE id = ?", (standort_id,))


def zu_token(conn, token: str) -> int | None:
    """Standort-ID zum Token. Verglichen werden die Hashes in gleichbleibender Zeit, über alle Proxys."""
    if not isinstance(token, str) or not token:
        return None
    gesucht, gefunden = _hash(token), None
    for r in conn.execute("SELECT id, token_hash FROM standort WHERE proxy = 1 AND token_hash IS NOT NULL"):
        if hmac.compare_digest(r["token_hash"], gesucht):
            gefunden = r["id"]
    return gefunden


def daten(standort_id: int, d) -> dict:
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
    """Datei standorte neben sip-aliases: Zeilen "<id> <wg_ip>" je Standort mit Proxy, dann "L<leitung> <id>" je
    Leitung an einem dieser Standorte (Kamailio nimmt eine Leitung aus dem Tunnel nur von ihrem Standort an)"""
    mit_proxy = "SELECT id, wg_ip FROM standort WHERE proxy = 1 AND wg_ip IS NOT NULL ORDER BY id"
    return ("".join(f"{r['id']} {r['wg_ip']}\n" for r in conn.execute(mit_proxy))
            + "".join(f"L{r['id']} {r['standort']}\n" for r in conn.execute(
                "SELECT l.id, l.standort FROM leitung l JOIN standort s ON s.id = l.standort "
                "WHERE s.proxy = 1 AND s.wg_ip IS NOT NULL ORDER BY l.id")))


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

    sperre = Sperre()            # Kopplung und Abruf: falsche Codes und Token je Adresse

    def gesperrt(ip: str):
        jetzt = _uhr()
        if sperre.gesperrt(ip, jetzt):
            return (jsonify(ok=False, error="Zu viele Fehlversuche, bitte später erneut versuchen."), 429,
                    {"Retry-After": str(sperre.rest(ip, jetzt))})
        return None

    def klartext(ip: str):
        """Code und Token nie im Klartext über das Internet: öffentliche Anfragen nur über HTTPS (wie /auth/local);
        im LAN (Testanlage, Zentrale ohne Traefik) auch über HTTP"""
        import zugriff
        if zugriff.oeffentlich(ip) and request.scheme != "https":
            return jsonify(ok=False, error=zugriff.NUR_HTTPS), 403
        return None

    @app.post("/api/anlage/standort/<int:sid>/kopplung")
    def kopplung_neu(sid):
        b = request.get_json(force=True, silent=True)
        b = b if isinstance(b, dict) else {}
        if grund := voraussetzung():
            return jsonify(ok=False, error=grund), 409
        if an.db.anlage().execute("SELECT 1 FROM standort WHERE id = ?", (sid,)).fetchone() is None:
            return jsonify(ok=False, error=f"Den Standort {sid} gibt es nicht."), 404
        from dienste import AgentFehler
        auftrag = None
        try:
            ag = _agent()
            if ag.aufruf("GET", "/umgebung").get("werte", {}).get("STANDORTE") != "1":
                if b.get("bestaetigt") is not True:
                    return jsonify(ok=False, bestaetigen=STANDORTE_EIN), 409
                auftrag = ag.aufruf("PUT", "/umgebung", {"STANDORTE": "1"}).get("auftrag")
        except AgentFehler as e:
            return jsonify(ok=False, error=e.text), e.status
        try:
            with an.lock:
                code, bis = kopplung_erzeugen(an.db.anlage(), sid, _uhr())
        except KeyError as e:
            return jsonify(ok=False, error=str(e.args[0])), 404
        aus = {"ok": True, "code": code, "befehl": befehl(code, zentrale_url(), os.environ.get("IMAGE_TAG", "").strip()),
               "gueltig_bis": bis}
        if auftrag:
            aus["auftrag"] = auftrag
        return jsonify(aus), 200, {"Cache-Control": "no-store"}

    @app.delete("/api/anlage/standort/<int:sid>/kopplung")
    def kopplung_weg(sid):
        with an.lock:
            kopplung_verwerfen(an.db.anlage(), sid)
        return jsonify(ok=True)

    @app.post("/client/v1/standort/koppeln")
    def standort_koppeln():
        import auth
        ip = auth.client_ip(request)
        if (antwort := klartext(ip)) is not None:
            return antwort
        if (antwort := gesperrt(ip)) is not None:
            return antwort
        b = request.get_json(force=True, silent=True)
        b = b if isinstance(b, dict) else {}
        try:
            with an.lock:
                aus = koppeln(an.db.anlage(), b.get("code"), b.get("wg_pub"), _uhr())
        except KopplungUngueltig:
            sperre.fehlschlag(ip, _uhr())
            return jsonify(ok=False, error=CODE_UNGUELTIG), 403
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except TunnelNichtBereit:
            return jsonify(ok=False, error=TUNNEL_STARTET), 503
        except KeyError as e:            # Standort zwischen Code und Kopplung gelöscht
            return jsonify(ok=False, error=str(e.args[0])), 404
        schreiben()
        print(f"Standort-Proxy: Standort {aus['standort']} gekoppelt ({aus['wg_ip']})", flush=True)
        return jsonify(ok=True, **aus), 200, {"Cache-Control": "no-store"}

    @app.get("/client/v1/standort/daten")
    def standort_daten():
        import auth
        ip = auth.client_ip(request)
        if (antwort := klartext(ip)) is not None:
            return antwort
        if (antwort := gesperrt(ip)) is not None:
            return antwort
        kopf = request.headers.get("Authorization", "")
        c = an.db.anlage()
        sid = zu_token(c, kopf[7:].strip()) if kopf[:7].lower() == "bearer " else None
        if sid is None:
            sperre.fehlschlag(ip, _uhr())
            return jsonify(ok=False, error="Token fehlt oder ist falsch."), 401
        c.execute("UPDATE standort SET zuletzt = ? WHERE id = ?", (_jetzt(), sid))
        return jsonify(ok=True, **daten(sid, an.daten(klartext=True))), 200, {"Cache-Control": "no-store"}
