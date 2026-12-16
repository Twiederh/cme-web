"""Name und Nummer des Anrufers verschlüsselt an die App (AES-256-GCM, Schlüssel je Gerät).

Format von `enc`: Base64 von nonce(12) || Chiffrat || Tag(16), das ist `AES.GCM.SealedBox.combined` von CryptoKit.
Klartext: JSON mit "display-name" und "from-uri", AAD = Call-ID (UTF-8)."""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger("pushenc")

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def instanz_id(roh: str) -> str:
    """'"<urn:uuid:ABC…>"' (mit oder ohne Anführungszeichen) -> 'abc…' (klein); keine UUID -> ''"""
    s = (roh or "").strip().strip('"').strip().lower()
    if s.startswith("<") and s.endswith(">"):
        s = s[1:-1]
    if s.startswith("urn:uuid:"):
        s = s[len("urn:uuid:"):]
    return s if _UUID.fullmatch(s) else ""


def _klartext_bytes(klartext: dict) -> bytes:
    nur = {"display-name": klartext.get("display-name", ""), "from-uri": klartext.get("from-uri", "")}
    return json.dumps(nur, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def verschluesseln(schluessel: bytes, call_id: str, klartext: dict, nonce: bytes | None = None) -> str:
    nonce = nonce if nonce is not None else os.urandom(12)
    chiffrat = AESGCM(schluessel).encrypt(nonce, _klartext_bytes(klartext), call_id.encode("utf-8"))
    return base64.b64encode(nonce + chiffrat).decode("ascii")


def entschluesseln(schluessel: bytes, call_id: str, enc: str) -> dict:
    try:
        roh = base64.b64decode(enc, validate=True)
        if len(roh) < 12 + 16:
            raise ValueError("zu kurz")
        klar = AESGCM(schluessel).decrypt(roh[:12], roh[12:], call_id.encode("utf-8"))
        return json.loads(klar.decode("utf-8"))
    except (binascii.Error, InvalidTag, UnicodeDecodeError, json.JSONDecodeError, TypeError) as e:
        raise ValueError(f"entschlüsseln fehlgeschlagen: {e}") from e


class GeraeteSchluessel:
    """`geraete.json` {instanz: schluessel_base64}; wird bei geänderter mtime neu gelesen."""

    def __init__(self, pfad: Path):
        self.pfad = Path(pfad)
        self._mtime: float | None = None
        self._daten: dict[str, bytes] = {}
        self._gewarnt = False

    def _laden(self) -> None:
        try:
            mtime = self.pfad.stat().st_mtime_ns
        except OSError:
            self._mtime, self._daten = None, {}
            return
        if mtime == self._mtime:
            return
        self._mtime = mtime
        try:
            roh = json.loads(self.pfad.read_text())
            if not isinstance(roh, dict):
                raise ValueError("kein Objekt")
            daten = {}
            for k, v in roh.items():
                b = base64.b64decode(v, validate=True)
                if len(b) == 32:
                    daten[str(k).lower()] = b
            self._daten, self._gewarnt = daten, False
        except (OSError, ValueError, TypeError, binascii.Error) as e:
            self._daten = {}
            if not self._gewarnt:
                log.warning("Geräteschlüssel %s unlesbar: %s", self.pfad, e)
                self._gewarnt = True

    def fuer(self, instanz: str) -> bytes | None:
        if not instanz:
            return None
        self._laden()
        return self._daten.get(instanz.lower())
