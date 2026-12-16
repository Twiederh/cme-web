"""Anmeldung und Zugriff in der Installation (nur Einmal-/Eigen-Modus von auth.py): zweiter Faktor (TOTP) und
„Verwaltung von außen“. Daten im DB-Dokument `anmeldung` (`totp`, `totp_letzter`, `totp_gen`, `totp_neu`, Fehlversuche, `sperre_bis`) und
`zugriff` (`extern`). Öffentliche Adresse = nicht in VERWALTUNG_NETZE (dieselbe Liste wie Traefik,
traefik_dyn.netze_aus_env) oder die Gateway-Adresse des Docker-Netzes (docker-proxy)."""
import ipaddress
import os
import threading
import time
from pathlib import Path
from urllib.parse import quote

from flask import jsonify, request

import totp
import traefik_dyn

AUSSTELLER = "CME-Anlage"
BENUTZER = "admin"
SPERRE = threading.Lock()      # jedes Lesen-Ändern-Schreiben des Dokuments anmeldung (Code, Zähler, Passwort)
NEU_GUELTIG = 600              # ausstehendes Geheimnis (Einrichten) verfällt nach 10 min
GRENZE = {"passwort": 10, "code": 5}     # Fehlversuche von außen bis zur Sperre
SPERRZEIT = 900
ZU_VIELE = "Zu viele Fehlversuche, bitte in 15 Minuten erneut versuchen."
EXTERN_AUS = "Anmeldung von außen ist ausgeschaltet."
CODE_FRAGE = "Bitte den Code aus der Authenticator-App eingeben."


def _gateway() -> str | None:
    ip = os.environ.get("TRAEFIK_IP", "").strip()
    try:
        ipaddress.IPv4Address(ip)
    except ValueError:
        return None
    return traefik_dyn.gateway(".".join(ip.split(".")[:3]))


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
    if str(a) == _gateway():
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


def totp_gen(cfgdir) -> int:
    """Zähler, der bei jedem Einrichten, Ersetzen und Entfernen des Faktors wächst; Sitzungen von außen merken ihn."""
    try:
        return int(_db(cfgdir).get("anmeldung", {}).get("totp_gen", 0) or 0)
    except Exception:
        return -1


def _fehlversuch(doc: dict, art: str, jetzt: float) -> None:
    doc[f"fehl_{art}"] = int(doc.get(f"fehl_{art}", 0) or 0) + 1
    if doc[f"fehl_{art}"] >= GRENZE[art]:
        doc["sperre_bis"] = jetzt + SPERRZEIT
        doc["fehl_passwort"] = doc["fehl_code"] = 0


def aussen_pruefen(cfgdir, passwort_richtig: bool, code: str):
    """Anmeldung von einer öffentlichen Adresse (Verwaltung von außen ist an). Gibt (None, totp_gen) bei Erfolg zurück,
    sonst (Status, Antwort). Zählt Fehlversuche (GRENZE) und sperrt dann SPERRZEIT lang; Erfolg setzt zurück.
    Der benutzte Zeitschritt wird gespeichert (derselbe Code gilt nur einmal)."""
    with SPERRE:
        db = _db(cfgdir)
        doc = db.get("anmeldung", {})
        jetzt = time.time()
        try:
            gesperrt = float(doc.get("sperre_bis", 0) or 0) > jetzt
        except (TypeError, ValueError):
            gesperrt = True
        if gesperrt:
            return 429, {"ok": False, "error": ZU_VIELE}
        if not passwort_richtig:
            _fehlversuch(doc, "passwort", jetzt)
            db.put("anmeldung", doc)
            return 401, {"ok": False, "error": "Benutzername oder Passwort falsch"}
        if not doc.get("totp"):               # extern an ohne Faktor gibt es nicht; sicherheitshalber
            return 403, {"ok": False, "error": EXTERN_AUS}
        if not code:
            return 401, {"ok": False, "totp": True, "error": CODE_FRAGE}
        schritt = totp.pruefen(doc.get("totp", ""), code, int(jetzt), doc.get("totp_letzter"))
        if schritt is None:
            _fehlversuch(doc, "code", jetzt)
            db.put("anmeldung", doc)
            return 401, {"ok": False, "totp": True, "error": "Der Code stimmt nicht."}
        doc["totp_letzter"] = schritt
        doc["fehl_passwort"] = doc["fehl_code"] = 0
        db.put("anmeldung", doc)
        return None, int(doc.get("totp_gen", 0) or 0)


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
    try:
        traefik_dyn.netze_aus_env()
    except ValueError as e:
        print(f"FEHLER: VERWALTUNG_NETZE ungültig ({e}) – cme-web behandelt jetzt ALLE Adressen als öffentlich "
              "(Verwaltung nur noch von außen mit zweitem Faktor, sonst gesperrt). Wert in .env korrigieren.", flush=True)

    def passwort_verlangen():
        pw = str((request.get_json(silent=True) or {}).get("passwort", ""))
        if passwort_ok(pw) is not True:
            time.sleep(1.0)
            return jsonify(ok=False, error="Das Passwort stimmt nicht."), 403
        return None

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
        if data["extern"] and (f := passwort_verlangen()):
            return f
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
        if geheimnis(cfgdir) and (f := passwort_verlangen()):     # Ersetzen nur mit Passwort
            return f
        g = totp.neues_geheimnis()
        with SPERRE:
            db = _db(cfgdir)
            doc = db.get("anmeldung", {})
            doc["totp_neu"] = {"geheim": g, "seit": int(time.time())}     # serverseitig, nicht im Cookie
            db.put("anmeldung", doc)
        url = otpauth(g)
        return jsonify(ok=True, geheimnis=g, otpauth=url, qr=_qr_svg(url))

    @app.post("/api/zugriff/totp/bestaetigen")
    def totp_bestaetigen():
        if (f := nur_admin()):
            return f
        code = str((request.get_json(silent=True) or {}).get("code", ""))
        with SPERRE:
            db = _db(cfgdir)
            doc = db.get("anmeldung", {})
            neu = doc.get("totp_neu") if isinstance(doc.get("totp_neu"), dict) else {}
            try:
                frisch = time.time() - float(neu.get("seit", 0)) <= NEU_GUELTIG
            except (TypeError, ValueError):
                frisch = False
            if not neu.get("geheim") or not frisch:
                return jsonify(ok=False, error="Bitte zuerst „Einrichten“ wählen."), 400
            schritt = totp.pruefen(neu["geheim"], code, int(time.time()), None)
            if schritt is None:
                return jsonify(ok=False, error="Der Code stimmt nicht. Uhrzeit des Telefons prüfen."), 400
            doc["totp"], doc["totp_letzter"] = neu["geheim"], schritt
            doc["totp_gen"] = int(doc.get("totp_gen", 0) or 0) + 1      # alte Sitzungen von außen gelten nicht mehr
            doc.pop("totp_neu", None)
            db.put("anmeldung", doc)
        return jsonify(ok=True)

    @app.delete("/api/zugriff/totp")
    def totp_entfernen():
        if (f := nur_admin()):
            return f
        if (f := passwort_verlangen()):
            return f
        with SPERRE:
            db = _db(cfgdir)
            doc = db.get("anmeldung", {})
            for k in ("totp", "totp_letzter", "totp_neu"):
                doc.pop(k, None)
            doc["totp_gen"] = int(doc.get("totp_gen", 0) or 0) + 1
            db.put("anmeldung", doc)
        z = db.get("zugriff", {})
        z["extern"] = False
        db.put("zugriff", z)
        _traefik(cfgdir)
        return jsonify(ok=True)
