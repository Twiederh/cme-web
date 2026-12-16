"""Zweiter Faktor nach RFC 6238 (TOTP): SHA-1, 6 Ziffern, 30 s, Fenster ±1 Zeitschritt.
Geheimnis: 20 Byte, Base32 ohne „=“. Nur Standardbibliothek."""
import base64
import hashlib
import hmac
import secrets
import struct

SCHRITT = 30
STELLEN = 6
FENSTER = 1


def neues_geheimnis() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _schluessel(geheimnis: str) -> bytes | None:
    s = str(geheimnis or "").strip().replace(" ", "").upper()
    if not s:
        return None
    try:
        k = base64.b32decode(s + "=" * (-len(s) % 8))
    except (ValueError, TypeError):
        return None
    return k or None


def _code_schritt(schluessel: bytes, schritt: int) -> str:
    h = hmac.new(schluessel, struct.pack(">Q", schritt), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    wert = struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF
    return str(wert % 10 ** STELLEN).zfill(STELLEN)


def code(geheimnis: str, zeit: int) -> str:
    k = _schluessel(geheimnis)
    if k is None:
        raise ValueError("Geheimnis leer oder kein Base32")
    return _code_schritt(k, int(zeit) // SCHRITT)


def pruefen(geheimnis: str, code: str, zeit: int, letzter: int | None) -> int | None:
    """Gibt den Zeitschritt des passenden Codes zurück, sonst None. Ein Zeitschritt bis einschließlich `letzter`
    (zuletzt benutzt) gilt nicht mehr: derselbe Code wird nicht zweimal angenommen."""
    k = _schluessel(geheimnis)
    c = str(code or "").strip().replace(" ", "")
    if k is None or len(c) != STELLEN or not c.isascii() or not c.isdigit():
        return None
    jetzt = int(zeit) // SCHRITT
    treffer = None
    for s in range(jetzt - FENSTER, jetzt + FENSTER + 1):
        if hmac.compare_digest(_code_schritt(k, s), c) and treffer is None:
            treffer = s
    if treffer is None:
        return None
    if letzter is not None:
        if isinstance(letzter, bool) or not isinstance(letzter, int):
            return None          # kaputter Eintrag: lieber ablehnen
        if treffer <= letzter:
            return None
    return treffer
