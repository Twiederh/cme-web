"""Hochladen von Cisco-Dateien mit eingeschalteter Anmeldung: multipart braucht den Kopf X-CME-Request.
Start: tests/run.sh test_cisco_upload_auth"""
import base64, contextlib, io, os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_SPOOL_DIR=d + "/spool",
                  VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="",
                  CISCO_DIR=d + "/cisco", TZ="Europe/Berlin", CME_WEB_USER="admin", CME_WEB_PASS="test-pass")
os.environ.pop("CME_HOST", None)
os.environ.pop("CME_ANMELDUNG", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cme_web


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
with contextlib.redirect_stdout(io.StringIO()):
    app = cme_web.create_app(anlage_asterisk.KeineCme(), "admin", "test-pass")
c = app.test_client()
auth = {"Authorization": "Basic " + base64.b64encode(b"admin:test-pass").decode()}


def post(headers):
    with contextlib.redirect_stdout(io.StringIO()):
        return c.post("/api/cisco/dateien", data={"datei": (io.BytesIO(b"x"), "CTU24.raw")},
                      content_type="multipart/form-data", headers=headers).status_code


def check(cond, msg):
    print("\u2713" if cond else "\u2717", msg)
    assert cond, msg


check(post({}) == 401, "ohne Anmeldung 401")
check(post(auth) == 415, "angemeldet, ohne X-CME-Request: 415")
check(post({**auth, "X-CME-Request": "1"}) == 200, "mit X-CME-Request: 200")
print("alle Prüfungen bestanden")
