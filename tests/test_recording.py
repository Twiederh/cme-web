"""Gesprächsaufzeichnung (recording.py): Teil 1 hält die Ausgabe mit CME fest (Fixture tests/daten/recording-cme-vorher.json),
Teil 2 prüft den Betrieb ohne CME mit einem Fake-Treiber. Start: tests/run.sh test_recording
Fixture neu schreiben (nur mit Absicht): FIXTURE_NEU=1, Repo schreibbar eingehängt."""
import json, os, shutil, sys, tempfile, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(CME_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", CME_HOST="192.168.11.4",
                  VM_HOST_IP="192.168.1.110", SIP_GW_NAME="sip-gw.example.de")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tests" / "daten" / "recording-cme-vorher.json"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


tmp = Path(tempfile.gettempdir())
cfg = tmp / "cme-web-demo-vm" / "config"
recdir = tmp / "cme-web-demo-rec"
for p in (tmp / "cme-web-demo-vm", recdir):
    shutil.rmtree(p, ignore_errors=True)

import cme_web
from db import open_db
import recording

# ---------------- Teil 1: mit CME, wie bisher ----------------

cfg.mkdir(parents=True)
DB = open_db(cfg)
DB.put("cme-apps", {"fax": [{"id": "f1", "number": "+4961871234", "name": "Fax", "email": ""}], "ivrs": []})
DB.put("cme-recording", {"internal": ["21", "+4961872024990", "+49301234"], "notice": True, "prefix": "8199"})
(cfg / "sounds").mkdir()
(cfg / "sounds" / "rec-notice.wav").write_bytes(b"RIFF")
app = cme_web.create_app(cme_web.DemoRouter())
c = app.test_client()
out = {"conf_mit_ansage": (cfg / "extensions_rec.conf").read_text()}
check("[cme-recnotice]" in out["conf_mit_ansage"] and "Playback(" in out["conf_mit_ansage"], "Wählplan mit Ansage geschrieben")
c.delete("/api/recording/notice")
out["conf_ohne_ansage"] = (cfg / "extensions_rec.conf").read_text()
check("Playback(" not in out["conf_ohne_ansage"], "Wählplan ohne Ansage")


def normal(j):
    j = json.loads(json.dumps(j))
    j["recordings"] = [{k: v for k, v in r.items() if k not in ("id", "start", "file")} for r in j["recordings"]]
    return j


out["get"] = normal(c.get("/api/recording").get_json())
out["get_suche"] = normal(c.get("/api/recording?q=Anna").get_json())
S = c.get("/api/recording").get_json()["settings"]
OK = {"enabled": True, "transcript": True, "mail": True, "emails": {"21": "name@example.com"}, "default_email": "chef@example.com",
      "retention_days": 30, "min_secs": 5, "notice": False, "prefix": "8123", "mode": "demand"}
puts = []
for name, body in (("gueltig", OK),
                   ("tage", {**OK, "retention_days": 4000}),
                   ("tage_text", {**OK, "retention_days": "abc"}),
                   ("sekunden", {**OK, "min_secs": 61}),
                   ("nummer", {**OK, "emails": {"2x": "name@example.com"}}),
                   ("mail", {**OK, "emails": {"21": "kaputt"}}),
                   ("standardmail", {**OK, "default_email": "kaputt"}),
                   ("vorwahl", {**OK, "prefix": "1"}),
                   ("vorwahl_belegt", {**OK, "prefix": "10"}),
                   ("modus", {**OK, "mode": "manchmal"})):
    r = c.put("/api/recording/settings", json=body)
    puts.append([name, r.status_code, r.get_json()])
out["put"] = puts
out["nach_put_settings"] = c.get("/api/recording").get_json()["settings"]
out["nach_put_datei"] = json.loads((cfg / "cme-recording.json").read_text())
out["nach_put_conf"] = (cfg / "extensions_rec.conf").read_text()

# laufendes Gespräch ein/aus
rid = "20261122-160000-abcdef"
(recdir / ".status.json").write_text(json.dumps({"time": time.time(), "active": [
    {"id": rid, "numbers": ["21", "+4971112345678"], "recording": False, "start": 1000}]}))
act = []
for name, ident, on in (("unbekannt", "20261122-160000-000000", True), ("ungueltig", "x", True), ("ein", rid, True), ("aus", rid, False)):
    r = c.post(f"/api/recording/active/{ident}", json={"on": on})
    st = json.loads((recdir / ".status.json").read_text())
    act.append([name, r.status_code, r.get_json(), [a["recording"] for a in st["active"]]])
out["active"] = act
out["control"] = json.loads((recdir / ".control.json").read_text())
r = c.post("/api/recording/router", json={"peers": []})
out["router_ohne_peers"] = [r.status_code, r.get_json()]

if os.environ.get("FIXTURE_NEU"):
    FIXTURE.write_text(json.dumps(out, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    print("Fixture geschrieben")
alt = json.loads(FIXTURE.read_text())
neu = json.loads(json.dumps(out, sort_keys=True))
for k in alt:
    check(alt[k] == neu[k], f"mit CME unverändert: {k}")
check(set(alt) == set(neu), "mit CME: gleiche Teile")
