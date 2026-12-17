"""Skript aufnahme-fertig (asterisk/aufnahme-fertig): .fertig für den Recorder nach dem Ende einer Aufnahme"""
import json, os, re, stat, subprocess, sys, tempfile, time
from pathlib import Path

SKRIPT = str(Path(__file__).resolve().parent.parent / "asterisk" / "aufnahme-fertig")
RE_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
ID = "20261216-101500-a1b2c3"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def lauf(eingang, *args):
    return subprocess.run([sys.executable, SKRIPT, *args], env={**os.environ, "AUFNAHME_EINGANG": str(eingang)},
                          capture_output=True, text=True)


def neu():
    return Path(tempfile.mkdtemp())


# Gespräch
e = neu()
(e / f"{ID}.sln16").write_bytes(b"\0\0" * 100)
r = lauf(e, ID, "out", "1", "21", "+4930123456")
check(r.returncode == 0, f"Aufruf: {r.stderr}")
f = json.loads((e / f"{ID}.fertig").read_text())
check(f == {"richtung": "out", "leitung": "1", "intern": "21", "extern": "+4930123456", "format": "D"}, f"Inhalt: {f}")
check(sorted(p.name for p in e.iterdir()) == [f"{ID}.fertig", f"{ID}.sln16"], "keine Reste (tmp-Datei weg)")
check(stat.S_IMODE((e / f"{ID}.fertig").stat().st_mode) == 0o664 and stat.S_IMODE((e / f"{ID}.sln16").stat().st_mode) == 0o664,
      "Dateien 0664 (Recorder liest und löscht)")

# je Seite eine Datei (MixMonitor r() und t(), so schreibt es der Wählplan)
e = neu()
(e / f"{ID}-r.sln16").write_bytes(b"\0\0" * 100)
(e / f"{ID}-t.sln16").write_bytes(b"\0\0" * 90)
check(lauf(e, ID, "out", "1", "21", "+4930123456").returncode == 0, "r/t: Aufruf")
f = json.loads((e / f"{ID}.fertig").read_text())
check(f["format"] == "rt" and f["richtung"] == "out", f"r/t: Inhalt {f}")
check(all(stat.S_IMODE((e / n).stat().st_mode) == 0o664 for n in (f"{ID}-r.sln16", f"{ID}-t.sln16")), "r/t: Dateien 0664")
e = neu()
(e / f"{ID}-t.sln16").write_bytes(b"\0\0")
check(lauf(e, ID, "in", "1", "", "+4930").returncode == 0 and (e / f"{ID}.fertig").exists(), "r/t: eine Seite genügt")

# eingehend, Nummern ohne Angaben
e = neu()
(e / f"{ID}.sln16").write_bytes(b"")
check(lauf(e, ID, "in", "3", "", "+4930999").returncode == 0, "leere Datei geht (kurzes Gespräch)")
f = json.loads((e / f"{ID}.fertig").read_text())
check(f["richtung"] == "in" and f["intern"] == "" and f["extern"] == "+4930999", f"eingehend ohne Anschluss: {f}")

# ohne Datei: kein .fertig (Voicemail, nie in einer Brücke)
e = neu()
check(lauf(e, ID, "in", "3", "", "+4930999").returncode == 0 and list(e.iterdir()) == [], "ohne Sprachdatei nichts anlegen")

# Eingaben werden geprüft
e = neu()
(e / f"{ID}.sln16").write_bytes(b"x")
check(lauf(e, "../x", "in", "3", "", "").returncode == 2, "ungültige ID abgelehnt")
check(lauf(e, ID, "quer", "3", "", "").returncode == 2, "ungültige Richtung abgelehnt")
check(lauf(e, ID, "in").returncode == 2, "zu wenige Argumente")
check(not (e / f"{ID}.fertig").exists(), "kein .fertig bei Fehlern")
r = lauf(e, ID, "in", "3x;y", "2;1", "+49 30$(x)")
f = json.loads((e / f"{ID}.fertig").read_text())
check(f["leitung"] == "3" and f["intern"] == "21" and f["extern"] == "+4930", f"Nummern gefiltert: {f}")

# Konferenz: Datei mit Zeitstempel -> neue ID
e = neu()
(e / "konf-4-1765880000.wav").write_bytes(b"RIFF")
r = lauf(e, "konf-4", "conf", "", "300", "", str(e / "konf-4-1765880000.wav"))
check(r.returncode == 0, f"conf: {r.stderr}")
fertig = [p for p in e.glob("*.fertig")]
rid = fertig[0].name[:-len(".fertig")]
check(len(fertig) == 1 and RE_ID.match(rid), f"ID im Format des Recorders: {rid}")
check((e / f"{rid}.wav").exists() and not list(e.glob("konf-*")), "Datei umbenannt")
check(rid.startswith(time.strftime("%Y%m%d-%H%M%S", time.localtime(1765880000))), "Zeit aus dem Zeitstempel im Namen")
f = json.loads(fertig[0].read_text())
check(f == {"richtung": "conf", "leitung": "", "intern": "300", "extern": "", "format": "mono"}, f"Inhalt conf: {f}")

# Konferenz: ohne genannte Datei die jüngste; fremde Datei wird nicht genommen
e = neu()
a, b = e / "konf-4.wav", e / "konf-4-1.wav"
a.write_bytes(b"alt")
os.utime(a, (1000, 1000))
b.write_bytes(b"neu")
(e / "konf-44.wav").write_bytes(b"Raum 44")
(e / "fremd.wav").write_bytes(b"x")
check(lauf(e, "konf-4", "conf", "", "300", "", "/etc/passwd").returncode == 0, "genannte Datei außerhalb des Eingangs zählt nicht")
rid = next(e.glob("*.fertig")).name[:-len(".fertig")]
check((e / f"{rid}.wav").read_bytes() == b"neu" and (e / "konf-4.wav").exists(), "jüngste Datei des Raums")
# niemand war im Raum
e = neu()
check(lauf(e, "konf-9", "conf", "", "", "").returncode == 0 and list(e.iterdir()) == [], "keine Datei: nichts anlegen")
check(lauf(e, "x-9", "conf", "", "", "").returncode == 2, "ungültiger Raumname")
print("ok")
