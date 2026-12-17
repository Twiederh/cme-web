"""Verschlüsselte Kennwörter der Leitungen (geheim.py)"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from geheim import Geheim


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


d = Path(tempfile.mkdtemp())
f = d / "anlage.key"
g = Geheim(f)
check(g.auf(b"x") is None and not f.exists(), "ohne Schlüsseldatei: nichts lesbar, Lesen legt keine an")
a, b = g.zu("Käse;1"), g.zu("Käse;1")
check(g.auf(a) == g.auf(b) == "Käse;1", "hin und zurück gleich")
check(a != b and isinstance(a, bytes), "zwei Verschlüsselungen desselben Texts sind verschieden")
check("Käse".encode() not in a, "kein Klartext")
check(f.stat().st_mode & 0o777 == 0o600, "Datei 0600")
alt = f.read_bytes()
check(Geheim(f).auf(a) == "Käse;1", "neues Objekt, gleiche Datei")
Geheim(f).zu("y")
check(f.read_bytes() == alt, "vorhandene Datei wird nicht ersetzt")
os.chmod(f, 0o660)      # das macht Asterisk beim Start mit dem ganzen Ordner
Geheim(f).auf(a)
check(f.stat().st_mode & 0o777 == 0o600, "Rechte werden wieder eng")
check(Geheim(d / "anderer.key").auf(a) is None, "keine Datei -> None")
h = Geheim(d / "anderer.key"); h.zu("x")
check(h.auf(a) is None, "anderer Schlüssel -> None")
f.unlink()
check(g.auf(a) is None, "Datei im Betrieb gelöscht -> None")
f.write_bytes(b"kaputt")
check(g.auf(a) is None, "kaputte Datei -> None")
try:
    g.zu("x")
    check(False, "kaputte Datei darf nicht verschlüsseln")
except OSError as e:
    check("anlage.key" in str(e) and f.read_bytes() == b"kaputt", f"kaputte Datei bleibt liegen, Meldung: {e}")
print("ok")
