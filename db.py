"""
Einstellungen von cme-web in einer SQLite-Datenbank: <VM_CONFIG_DIR>/cme-web.db

Die früheren JSON-Dateien sind Dokumente in der Tabelle "dokument" (Name = Dateiname ohne .json, Inhalt = JSON).
Beim Öffnen wird jede Datei übernommen, deren Name noch nicht in der Tabelle steht. Die Dateien bleiben als
Sicherung liegen und werden danach nicht mehr gelesen. Eine kaputte Datei bleibt unverändert, steht in
import_errors und wird beim nächsten Start wieder versucht.

Nur cme-web schreibt in die Datenbank.

Zurück zu einer älteren Fassung von cme-web:
    python3 db.py --export <VM_CONFIG_DIR> <Zielordner>      schreibt alle Dokumente wieder als <name>.json
Vor einem erneuten Umstieg cme-web.db* löschen, sonst gilt der alte Stand aus der Datenbank.
"""

import copy
import json
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

DATEI = "cme-web.db"
VERSION = 1
NAMEN = ("cme-acme", "cme-apps", "cme-conf", "cme-jitsi", "cme-phoneapp", "cme-phoneapp-creds",
         "cme-phoneapp-mobile", "cme-queues", "cme-recording", "cme-sharedline", "cme-sharedline-apps",
         "cme-users", "cme-voicemail", "phonebook", "phonecfg")

SCHEMA = """
CREATE TABLE IF NOT EXISTS dokument (
    name   TEXT PRIMARY KEY,
    inhalt TEXT NOT NULL,
    stand  TEXT NOT NULL
)"""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Db:
    def __init__(self, cfgdir: Path):
        self.dir = Path(cfgdir)
        self.path = self.dir / DATEI
        self.import_errors: list[str] = []
        self._local = threading.local()     # eine Verbindung je Thread
        self._lock = threading.Lock()
        self._ready = False
        self._prepare()

    def _writable(self) -> bool:
        return os.access(self.dir, os.W_OK)

    def _prepare(self) -> bool:
        """Datenbank anlegen und Dateien übernehmen. False, solange der Ordner nicht beschreibbar ist: Bei einer
        Neuinstallation gibt ihn erst der Asterisk-Container frei, cme-web kann früher starten."""
        if self._ready:
            return True
        with self._lock:
            if self._ready:
                return True
            if not self.path.exists():
                try:
                    self.dir.mkdir(parents=True, exist_ok=True)
                except OSError:
                    return False
                if not self._writable():
                    return False
                # gleich mit 0600 anlegen, -wal und -shm übernehmen die Rechte
                os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
            os.chmod(self.path, 0o600)
            c = self._conn()
            c.execute("PRAGMA journal_mode = WAL")
            v = c.execute("PRAGMA user_version").fetchone()[0]
            if v > VERSION:
                raise RuntimeError(f"{self.path} stammt von einer neueren Fassung von cme-web "
                                   f"(Stand {v}, diese kennt {VERSION}).")
            c.execute(SCHEMA)
            if v < VERSION:
                c.execute(f"PRAGMA user_version = {VERSION}")
            self._import(c)
            self._ready = True
            return True

    def _import(self, c: sqlite3.Connection) -> None:
        have = {r["name"] for r in c.execute("SELECT name FROM dokument")}
        for name in NAMEN:
            f = self.dir / f"{name}.json"
            if name in have or not f.exists():
                continue
            try:
                value = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                self.import_errors.append(f.name)
                print(f"Datenbank: {f.name} nicht übernommen, Datei bleibt liegen ({type(e).__name__}: {e})", flush=True)
                continue
            # OR IGNORE: ein zweiter Prozess kann schneller gewesen sein
            c.execute("INSERT OR IGNORE INTO dokument VALUES (?, ?, ?)",
                      (name, json.dumps(value, ensure_ascii=False), _now()))
            print(f"Datenbank: {f.name} übernommen", flush=True)

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=5, isolation_level=None)     # busy_timeout 5000
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            self._local.conn = c
        return c

    def connect(self) -> sqlite3.Connection:
        """Verbindung dieses Threads (Autocommit; mehrere Änderungen in BEGIN IMMEDIATE … COMMIT)"""
        if not self._prepare():
            raise PermissionError(f"{self.dir} ist nicht beschreibbar.")
        return self._conn()

    def get(self, name: str, default):
        """Kopie des Dokuments oder der Vorgabe"""
        if not self._prepare():
            try:
                return json.loads((self.dir / f"{name}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return copy.deepcopy(default)
        r = self._conn().execute("SELECT inhalt FROM dokument WHERE name = ?", (name,)).fetchone()
        return copy.deepcopy(default) if r is None else json.loads(r["inhalt"])

    def put(self, name: str, value) -> None:
        text = json.dumps(value, ensure_ascii=False)
        self.connect().execute(
            "INSERT INTO dokument VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET inhalt = excluded.inhalt, stand = excluded.stand", (name, text, _now()))


_dbs: dict[Path, Db] = {}
_dbs_lock = threading.Lock()


def open_db(cfgdir: Path) -> Db:
    """Je Ordner ein Objekt im Prozess"""
    key = Path(cfgdir).resolve()
    with _dbs_lock:
        if key not in _dbs:
            _dbs[key] = Db(key)
        return _dbs[key]


def export(cfgdir: Path, ziel: Path) -> list[str]:
    path = Path(cfgdir) / DATEI
    if not path.exists():
        raise SystemExit(f"{path} gibt es nicht.")
    c = sqlite3.connect(path, timeout=5)
    ziel = Path(ziel)
    ziel.mkdir(parents=True, exist_ok=True)
    names = []
    for name, text in c.execute("SELECT name, inhalt FROM dokument ORDER BY name"):
        tmp = ziel / f".{name}.json.tmp"
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as f:
            f.write(json.dumps(json.loads(text), indent=1, ensure_ascii=False))
        tmp.replace(ziel / f"{name}.json")
        names.append(name)
    c.close()
    return names


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--export":
        raise SystemExit("Aufruf: python3 db.py --export <Konfigurationsordner> <Zielordner>")
    print("Geschrieben: " + ", ".join(export(Path(sys.argv[2]), Path(sys.argv[3]))))
