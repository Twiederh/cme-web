"""Test der Rückruf-Kürzel (kamailio/passwd2htable.py --callbacks). Start: python3 tests/test_callbacks.py"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
fails = 0


def check(ok, name):
    global fails
    print(("ok   " if ok else "FAIL ") + name)
    fails += 0 if ok else 1


d = Path(tempfile.mkdtemp())
now = int(time.time())
(d / "callbacks").write_text(
    f" 3(42) NOTICE: <script>: XN: *912345678 a@x.de thomas {now}\n"
    "irgendwas anderes\n"
    f" 3(42) NOTICE: <script>: XN: *911111111 alt@x.de thomas {now - 100 * 86400}\n"
    f" 3(42) NOTICE: <script>: XN: *922222222 a:b@x.de thomas {now}\n"
    f" 3(42) NOTICE: <script>: XN: *912345678 b@y.de anna {now}\n")
out = subprocess.run([sys.executable, "-I", f"{ROOT}/kamailio/passwd2htable.py", "--callbacks",
                      str(d / "callbacks"), str(d / "db")], capture_output=True, text=True)
check(out.returncode == 0 and out.stdout.strip() == "1", "ein gültiger Eintrag")
tab = (d / "db" / "ext_callback").read_text().splitlines()
check(tab[0].startswith("key_name(str)"), "Kopfzeile db_text")
check("*912345678:0:0:b@y.de:0" in tab and "l*912345678:0:0:anna:0" in tab, "letzter Eintrag gilt")
check(not any("*911111111" in l or "a:b" in l for l in tab), "alt bzw. ungültig verworfen")
check((d / "callbacks").read_text() == f"XN: *912345678 b@y.de anna {now}\n", "Datei gekürzt")
out = subprocess.run([sys.executable, "-I", f"{ROOT}/kamailio/passwd2htable.py", "--callbacks",
                      str(d / "fehlt"), str(d / "db2")], capture_output=True, text=True)
check(out.returncode == 0 and (d / "db2" / "ext_callback").read_text().count("\n") == 1, "ohne Datei leere Tabelle")
sys.exit(1 if fails else 0)
