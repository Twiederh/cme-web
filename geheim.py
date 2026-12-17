"""
geheim.py - Kennwörter der Leitungen verschlüsselt in der Datenbank

Der Schlüssel liegt als Datei daneben (ANLAGE_KEY_FILE, Standard <VM_CONFIG_DIR>/anlage.key), nicht in der Datenbank.
Fehlt er, etwa nach einem Umzug, sind die Kennwörter nicht mehr lesbar und müssen neu eingegeben werden.
"""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class Geheim:
    def __init__(self, datei: Path):
        self.datei = Path(datei)

    def _fernet(self) -> Fernet | None:
        """None: keine Datei"""
        try:
            key = self.datei.read_bytes()
        except FileNotFoundError:
            return None
        if self.datei.stat().st_mode & 0o077:       # Asterisk gibt den Ordner beim Start für die Gruppe frei
            os.chmod(self.datei, 0o600)
        try:
            return Fernet(key.strip())
        except ValueError:
            raise OSError(f"Die Schlüsseldatei {self.datei} ist unlesbar. Datei wiederherstellen oder löschen, dann die "
                          "Kennwörter der Leitungen neu eingeben.") from None

    def zu(self, text: str) -> bytes:
        f = self._fernet()
        if f is None:
            # erst vollständig schreiben, dann unter dem Namen ablegen; link ersetzt keine vorhandene Datei
            tmp = self.datei.with_name(f".{self.datei.name}.{os.getpid()}.tmp")
            tmp.unlink(missing_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as d:
                d.write(Fernet.generate_key())
            try:
                os.link(tmp, self.datei)
            except FileExistsError:
                pass
            finally:
                tmp.unlink(missing_ok=True)
            f = self._fernet()
        return f.encrypt(text.encode())

    def auf(self, blob: bytes) -> str | None:
        """None: Schlüssel fehlt oder passt nicht"""
        try:
            f = self._fernet()
            return f.decrypt(bytes(blob)).decode() if f else None
        except (InvalidToken, OSError):
            return None
