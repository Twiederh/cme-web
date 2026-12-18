"""Standort-Proxy „Zentrale verbindet“: Weg durch den Tunnel zu cme-web (TUNNEL_WEB_PORT, nur koppeln und daten)"""
import json, os, socket, sys, tempfile, threading, time, urllib.error, urllib.request
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", CME_ANMELDUNG="offen", CME_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.1.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="",
                  NOTRUF_TEST="9110", IMAGE_TAG="abc123")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk, cme_web, standort_proxy


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = cme_web.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
P = standort_proxy.TUNNEL_WEB_PORT
TUNNEL = f"http://10.99.0.1:{P}"
TUNNEL_ENV = {"REMOTE_ADDR": "10.99.0.2"}

check(P == 8091, "Tunnelport 8091 (Aufgabe 1)")

# --- normaler Weg unverändert ---
check(c.get("/api/anlage").status_code == 200, "WEB_PORT: /api/anlage wie bisher")
check(c.get("/api/anlage", headers={"X-Forwarded-Port": str(P), "Host": f"10.99.0.1:{P}"}).status_code == 200,
      "WEB_PORT: Host/X-Forwarded-Port mit Tunnelport ändern nichts")
r = c.get("/client/v1/standort/daten")
check(r.status_code == 401, f"WEB_PORT: daten ohne Token 401 ({r.status_code})")


def tunnel(methode, pfad, **kw):
    return c.open(pfad, method=methode, base_url=TUNNEL, environ_base=TUNNEL_ENV, **kw)


# --- durch den Tunnel nur die zwei Pfade ---
for m, pfad in (("GET", "/api/anlage"), ("GET", "/"), ("GET", "/einrichtung"), ("GET", "/healthz"), ("GET", "/login"),
                ("POST", "/api/auth/local"), ("GET", "/client/v1/info"), ("GET", "/client/v1/standort/daten/"),
                ("GET", "//client/v1/standort/daten"), ("GET", "/client/v1/standort/daten/../../../api/anlage"),
                ("GET", "/client/v1/standort"), ("PUT", "/api/anlage/standort/1"), ("GET", "/hooks/jitsi/lobby"),
                ("GET", "/static/anlage.js")):
    r = tunnel(m, pfad)
    check(r.status_code == 404, f"Tunnel: {m} {pfad} -> 404 ({r.status_code})")
r = tunnel("GET", "/api/anlage", headers={"X-Forwarded-Port": "8080", "Host": "192.168.1.110:8080"})
check(r.status_code == 404, f"Tunnel: gefälschter Host/X-Forwarded-Port hilft nicht ({r.status_code})")

r = tunnel("GET", "/client/v1/standort/daten")
check(r.status_code == 401 and "Token" in r.get_json()["error"], f"Tunnel: daten erreicht die Route ({r.status_code})")
r = tunnel("POST", "/client/v1/standort/koppeln", json={"code": "x" * 22, "wg_pub": "A" * 43 + "="})
check(r.status_code == 403 and r.get_json()["error"] == standort_proxy.CODE_UNGUELTIG,
      f"Tunnel: koppeln erreicht die Route über HTTP ({r.status_code} {r.get_json()})")
# X-Forwarded-For aus dem Tunnel wirkt nicht (die Route sähe sonst eine öffentliche Adresse und verlangte HTTPS)
r = tunnel("GET", "/client/v1/standort/daten", headers={"X-Forwarded-For": "8.8.8.8", "X-Forwarded-Proto": "https"})
check(r.status_code == 401, f"Tunnel: X-Forwarded-* entfernt ({r.status_code} {r.get_json()})")

# VERWALTUNG_NETZE ohne Tunnelnetz: 10.99.0.x gilt als öffentlich; durch den Tunnel trotzdem HTTP (Merkmal der Hülle)
import zugriff
os.environ["VERWALTUNG_NETZE"] = "192.168.1.0/24"
check(zugriff.oeffentlich("10.99.0.2"), "VERWALTUNG_NETZE ohne Tunnelnetz: 10.99.0.2 öffentlich")
r = tunnel("GET", "/client/v1/standort/daten")
check(r.status_code == 401 and "Token" in r.get_json()["error"], f"Tunnel mit VERWALTUNG_NETZE: daten 401 ({r.status_code} {r.get_json()})")
r = tunnel("POST", "/client/v1/standort/koppeln", json={"code": "x" * 22, "wg_pub": "A" * 43 + "="})
check(r.status_code == 403 and r.get_json()["error"] == standort_proxy.CODE_UNGUELTIG,
      f"Tunnel mit VERWALTUNG_NETZE: koppeln CODE_UNGUELTIG ({r.status_code} {r.get_json()})")
# dieselbe Adresse am normalen Port: weiter nur HTTPS; das Merkmal lässt sich nicht von außen setzen
r = c.get("/client/v1/standort/daten", environ_base={"REMOTE_ADDR": "10.99.0.2"})
check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS, f"WEB_PORT öffentlich: daten nur HTTPS ({r.status_code})")
r = c.get("/client/v1/standort/daten", environ_base={"REMOTE_ADDR": "10.99.0.2", standort_proxy.TUNNEL_MERKMAL: True},
          headers={"Cme-Tunnel": "1"})
check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS,
      f"WEB_PORT: Merkmal aus der Umgebung des normalen Ports gelöscht ({r.status_code})")
r = c.post("/client/v1/standort/koppeln", json={"code": "x" * 22, "wg_pub": "A" * 43 + "="}, environ_base={"REMOTE_ADDR": "10.99.0.2"})
check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS, f"WEB_PORT öffentlich: koppeln nur HTTPS ({r.status_code})")
del os.environ["VERWALTUNG_NETZE"]

# --- waitress: zwei Ports, SERVER_PORT kommt vom Socket ---
check(cme_web.listen_adressen("0.0.0.0", 8080, True) == "0.0.0.0:8080 0.0.0.0:8091", "listen mit Tunnelport (ohne CME)")
check(cme_web.listen_adressen("0.0.0.0", 8080, False) == "0.0.0.0:8080", "listen ohne Tunnelport (mit CME)")
check(cme_web.listen_adressen("::", 8080, True) == "[::]:8080 [::]:8091", "listen IPv6 in Klammern")


def frei():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


from waitress.server import create_server


def mini(environ, start_response):
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"ok"]


p1, p2 = frei(), frei()
srv = create_server(standort_proxy.TunnelWeg(mini, p2), listen=f"127.0.0.1:{p1} 127.0.0.1:{p2}")
threading.Thread(target=srv.run, daemon=True).start()
time.sleep(0.3)


def holen(port, pfad, kopf=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{pfad}", headers=kopf or {}), timeout=5) as a:
            return a.status
    except urllib.error.HTTPError as e:
        return e.code


check(holen(p1, "/api/anlage") == 200, "waitress: normaler Port lässt alles durch")
check(holen(p2, "/api/anlage") == 404, "waitress: Tunnelport sperrt /api/anlage")
check(holen(p2, "/api/anlage", {"Host": f"127.0.0.1:{p1}", "X-Forwarded-Port": str(p1)}) == 404,
      "waitress: Tunnelport trotz Host/X-Forwarded-Port des normalen Ports")
check(holen(p2, "/client/v1/standort/daten") == 200, "waitress: Tunnelport lässt daten durch")
srv.close()
