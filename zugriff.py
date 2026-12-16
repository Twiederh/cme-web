"""Anmeldung und Zugriff in der Installation (nur Einmal-/Eigen-Modus von auth.py): zweiter Faktor (TOTP) und
„Verwaltung von außen“. Daten im DB-Dokument `anmeldung` (`totp`, `totp_letzter`) und `zugriff` (`extern`).
Öffentliche Adresse = nicht in VERWALTUNG_NETZE (dieselbe Liste wie Traefik, traefik_dyn.netze_aus_env)."""
import ipaddress
import threading
import time
from pathlib import Path
from urllib.parse import quote

from flask import jsonify, request, session

import totp
import traefik_dyn

AUSSTELLER = "CME-Anlage"
BENUTZER = "admin"
SPERRE = threading.Lock()      # Code prüfen und totp_letzter speichern in einem Zug (kein doppeltes Benutzen)


def oeffentlich(ip: str) -> bool:
    """True, wenn die Adresse nicht in VERWALTUNG_NETZE liegt. Unlesbare Adresse oder ungültige Netzliste:
    öffentlich (lieber gesperrt als offen)."""
    try:
        a = ipaddress.ip_address(str(ip or "").split("%")[0])
        if getattr(a, "ipv4_mapped", None):
            a = a.ipv4_mapped
        netze = [ipaddress.ip_network(n, strict=False) for n in traefik_dyn.netze_aus_env()]
    except ValueError:
        return True
    return not any(a.version == n.version and a in n for n in netze)


def _db(cfgdir):
    from db import open_db
    return open_db(cfgdir)


def extern_an(cfgdir) -> bool:
    try:
        return bool(_db(cfgdir).get("zugriff", {}).get("extern", False))
    except Exception:
        return False


def geheimnis(cfgdir) -> str:
    try:
        return str(_db(cfgdir).get("anmeldung", {}).get("totp", "") or "")
    except Exception:
        return ""


def code_pruefen(cfgdir, code: str) -> bool:
    """Code gegen das gespeicherte Geheimnis; merkt sich den Zeitschritt (Wiederverwendung abgelehnt)."""
    with SPERRE:
        db = _db(cfgdir)
        doc = db.get("anmeldung", {})
        schritt = totp.pruefen(doc.get("totp", ""), code, int(time.time()), doc.get("totp_letzter"))
        if schritt is None:
            return False
        doc["totp_letzter"] = schritt
        db.put("anmeldung", doc)
        return True


def otpauth(geheim: str) -> str:
    return (f"otpauth://totp/{quote(AUSSTELLER)}:{BENUTZER}?secret={geheim}&issuer={quote(AUSSTELLER)}")


def _qr_svg(text: str) -> str:
    try:
        import io
        import segno
    except ImportError:
        return ""
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=5, border=2, xmldecl=False, svgns=True)
    return buf.getvalue().decode()


def _traefik(cfgdir) -> None:
    try:
        traefik_dyn.aktualisieren(cfgdir)
    except Exception as e:       # Einstellung bleibt gespeichert; Traefik folgt beim nächsten Schreiben
        print(f"Traefik: dynamische Datei nicht geschrieben ({e})", flush=True)


def register(app, cfgdir, whoami, passwort_ok) -> None:
    """whoami() = angemeldeter Benutzer (auth.py); passwort_ok(pw) -> True/False/None (eigenes Passwort)."""
    cfgdir = Path(cfgdir)

    def nur_admin():
        u = whoami()
        if not u:
            return jsonify(ok=False, error="Nicht angemeldet", login="/login"), 401
        if not u.get("admin"):
            return jsonify(ok=False, error="Keine Berechtigung (nur für Administratoren)."), 403
        return None

    @app.get("/api/zugriff")
    def zugriff_get():
        if (f := nur_admin()):
            return f
        try:
            netze, fehler = traefik_dyn.netze_aus_env(), ""
        except ValueError as e:
            netze, fehler = [], f"VERWALTUNG_NETZE ungültig ({e}) – alle Adressen gelten als öffentlich."
        return jsonify(ok=True, extern=extern_an(cfgdir), totp=bool(geheimnis(cfgdir)),
                       verwaltung_netze=netze, netze_fehler=fehler)

    @app.put("/api/zugriff")
    def zugriff_put():
        if (f := nur_admin()):
            return f
        data = request.get_json(silent=True) or {}
        if not isinstance(data.get("extern"), bool):
            return jsonify(ok=False, error="extern muss true oder false sein."), 400
        if data["extern"] and not geheimnis(cfgdir):
            return jsonify(ok=False, error="Erst den zweiten Faktor einrichten."), 400
        db = _db(cfgdir)
        doc = db.get("zugriff", {})
        doc["extern"] = data["extern"]
        db.put("zugriff", doc)
        _traefik(cfgdir)
        return jsonify(ok=True, extern=data["extern"])

    @app.post("/api/zugriff/totp/start")
    def totp_start():
        if (f := nur_admin()):
            return f
        g = totp.neues_geheimnis()
        session["totp_neu"] = g
        url = otpauth(g)
        return jsonify(ok=True, geheimnis=g, otpauth=url, qr=_qr_svg(url))

    @app.post("/api/zugriff/totp/bestaetigen")
    def totp_bestaetigen():
        if (f := nur_admin()):
            return f
        g = session.get("totp_neu")
        if not g:
            return jsonify(ok=False, error="Bitte zuerst „Einrichten“ wählen."), 400
        code = str((request.get_json(silent=True) or {}).get("code", ""))
        with SPERRE:
            schritt = totp.pruefen(g, code, int(time.time()), None)
            if schritt is None:
                return jsonify(ok=False, error="Der Code stimmt nicht. Uhrzeit des Telefons prüfen."), 400
            db = _db(cfgdir)
            doc = db.get("anmeldung", {})
            doc["totp"], doc["totp_letzter"] = g, schritt
            db.put("anmeldung", doc)
        session.pop("totp_neu", None)
        return jsonify(ok=True)

    @app.delete("/api/zugriff/totp")
    def totp_entfernen():
        if (f := nur_admin()):
            return f
        pw = str((request.get_json(silent=True) or {}).get("passwort", ""))
        if passwort_ok(pw) is not True:
            time.sleep(1.0)
            return jsonify(ok=False, error="Das Passwort stimmt nicht."), 403
        db = _db(cfgdir)
        doc = db.get("anmeldung", {})
        doc.pop("totp", None)
        doc.pop("totp_letzter", None)
        db.put("anmeldung", doc)
        z = db.get("zugriff", {})
        z["extern"] = False
        db.put("zugriff", z)
        _traefik(cfgdir)
        return jsonify(ok=True)
