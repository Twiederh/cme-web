"""Mit ANLAGE=cme gibt es nichts von Cisco-Telefonen: kein Feld cisco, keine Routen. Start: tests/run.sh test_cisco_cme"""
import os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec",
                  CME_HOST="192.168.11.4", VM_HOST_IP="192.168.1.110", SIP_GW_NAME="gw.eigen.test")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cme_web


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


app = cme_web.create_app(cme_web.DemoRouter())
c = app.test_client()
check(app.config.get("CISCO_NEU") is None and app.config.get("CISCO_PRUEFEN") is None, "keine Haken")
r = c.post("/api/phoneapp/mobiles", json={"name": "LAB6901", "dn": "21", "art": "telefon",
                                          "cisco": {"modell": "6901", "mac": "E840400D4BEE"}})
check(r.status_code == 400 and r.get_json()["error"] == "Unbekannte Art des Geräts.", "art=telefon mit cisco abgelehnt")
r = c.post("/api/phoneapp/mobiles", json={"name": "MOBx", "dn": "21", "cisco": {"modell": "6901", "mac": "E840400D4BEE"}})
check(r.status_code == 400, "cisco bei einer App abgelehnt")
check(not any(r.rule.startswith("/api/cisco") for r in app.url_map.iter_rules()), "keine Routen /api/cisco")
print("ok")
