"""Relay in der Rolle rand (Rand-Proxy R1, Notbetrieb): Zugang aus rand/push.json, Geräteschlüssel aus
rand/geraete.json (beides vom Abruf). Name und Nummer verlassen den Rand nur verschlüsselt: ohne Schlüssel des Geräts
geht der Push ohne Name und Nummer hinaus, unabhängig vom Parameter enc."""
import asyncio, base64, io, json, logging, os, sys, tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
RAND = TMP / "rand"
RAND.mkdir()
os.environ.update(RELAY_HTTP_PORT="18093", RELAY_LOCALPUSH_PORT="15073", APNS_KEY_PATH="/nonexistent",
                  RELAY_DATA_DIR=str(TMP / "data"), RELAY_ROLLE="rand", RELAY_RAND_DIR=str(RAND))
os.environ.pop("PUSH_ZENTRALE_URL", None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "push-relay"))
import httpx
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import pushenc, relay

fehler = []


def check(bed, text):
    print(("ok   " if bed else "FEHL ") + text)
    if not bed:
        fehler.append(text)


protokoll = io.StringIO()
logging.basicConfig(level=logging.INFO, stream=protokoll)

K = bytes(range(32))
U = "0a1b2c3d-0000-4000-8000-abcdef012345"
FREMD = "11111111-1111-4111-8111-111111111111"
PEM = ec.generate_private_key(ec.SECP256R1()).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def schreiben(name, inhalt):
    p = RAND / name
    p.write_text(json.dumps(inhalt))
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))      # mtime sicher anders


schreiben("geraete.json", {U: base64.b64encode(K).decode()})
schreiben("push.json", {"apns_key": PEM, "key_id": "ABCDEFGHIJ", "team_id": "KLMNOPQRST", "env": "production"})

cfg = relay.Config()
check(cfg.rolle == "rand" and cfg.rand_dir == str(RAND), "Rolle rand, Ordner aus RELAY_RAND_DIR")
keys = relay.RandKeyStore(cfg)
cur = keys.current()
check(cur is not None and cur["key_id"] == "ABCDEFGHIJ" and cur["team_id"] == "KLMNOPQRST" and cur["env"] == "production"
      and "BEGIN PRIVATE KEY" in cur["pem"], "APNs-Zugang aus push.json")
v1 = keys.version
schreiben("push.json", {"apns_key": PEM, "key_id": "ABCDEFGHIK", "team_id": "KLMNOPQRST", "env": "auto"})
check(keys.version != v1 and keys.current()["key_id"] == "ABCDEFGHIK", "neue push.json: neue Version (JWT neu)")
for kaputt in (None, {"apns_key": "kein pem", "key_id": "ABCDEFGHIJ", "team_id": "KLMNOPQRST"},
               {"apns_key": PEM, "key_id": "kurz", "team_id": "KLMNOPQRST"}, {"zentrale_url": "https://x", "schluessel": "k"}):
    schreiben("push.json", kaputt)
    check(keys.current() is None, f"kein APNs-Zugang bei {str(kaputt)[:40]}")
(RAND / "push.json").write_text("{kaputt")
os.utime(RAND / "push.json", ns=(1, 3))
check(keys.current() is None, "kaputte push.json: kein Zugang")
try:
    keys.save(PEM.encode(), "ABCDEFGHIJ", "KLMNOPQRST", "auto")
    check(False, "Speichern am Rand muss scheitern")
except relay.KeyError_:
    pass

# Weiterleitung an den zentralen Push-Dienst: Adresse und Schlüssel aus push.json
weiter = relay.RandZentrale(cfg)
schreiben("push.json", {"zentrale_url": "https://push.example.test/", "schluessel": "cpz1.0123abcd." + "x" * 43})
check(weiter.aktiv and weiter.url == "https://push.example.test", "Zentrale aus push.json")
schreiben("push.json", None)
check(not weiter.aktiv, "push null: keine Zentrale")

TOK = "a" * 64
gesendet = []


async def main():
    apns = relay.APNs(cfg, keys)
    hub = relay.LocalPushHub(cfg)

    async def attrappe(token, call, sandbox):
        gesendet.append(("apns", relay.voip_payload(call)))
        return 200, ""
    apns.send_voip = attrappe

    async def zentrale_voip(token, call, umgebung, wechseln):
        gesendet.append(("zentrale", dict(call)))
        return 200, ""
    weiter.voip = zentrale_voip
    runner = relay.app_runner(cfg, relay.build_app(cfg, hub, apns, weiter=weiter)); await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 18093).start()
    base = "http://127.0.0.1:18093/push"
    p = {"type": "apple", "pn-prid": f"{TOK}:voip", "call-id": "cid1", "from-uri": "sip:0711999@example.de",
         "from-name-hex": '"Jörg Müller"'.encode().hex(), "uid": f'"<urn:uuid:{U.upper()}>"'}
    async with httpx.AsyncClient() as c:
        # kein Zugang: 503
        r = await c.get(base, params=p)
        check(r.status_code == 503, f"push null: 503 ({r.status_code})")

        schreiben("push.json", {"apns_key": PEM, "key_id": "ABCDEFGHIJ", "team_id": "KLMNOPQRST", "env": "production"})
        # mit Schlüssel des Geräts: verschlüsselt, auch ohne enc=1
        for extra in ({}, {"enc": "1"}):
            r = await c.get(base, params={**p, **extra})
            wie, pl = gesendet.pop()
            klar = json.dumps(pl, ensure_ascii=False)
            check(r.status_code == 200 and wie == "apns", f"APNs mit eigenem Schlüssel ({extra})")
            check("Jörg" not in klar and "0711999" not in klar and pl["display-name"] == "" and pl["from-uri"] == "",
                  f"kein Klartext im Push ({extra})")
            check(pushenc.entschluesseln(K, "cid1", pl["enc"]) == {"display-name": "Jörg Müller",
                                                                     "from-uri": "sip:0711999@example.de"},
                  f"enc entschlüsselbar ({extra})")
        # ohne Schlüssel des Geräts: weder Name noch Nummer, kein enc
        for extra in ({"uid": f'"<urn:uuid:{FREMD}>"', "enc": "1"}, {"uid": ""}):
            r = await c.get(base, params={**p, **extra})
            wie, pl = gesendet.pop()
            klar = json.dumps(pl, ensure_ascii=False)
            check(r.status_code == 200 and "enc" not in pl and pl["display-name"] == "" and pl["from-uri"] == ""
                  and "Jörg" not in klar and "0711999" not in klar, f"ohne Geräteschlüssel Name leer ({extra})")
        # Abbruch: ohne Name
        r = await c.get(base, params={**p, "cancel": "1"})
        wie, pl = gesendet.pop()
        check(pl.get("cancel") is True and pl["display-name"] == "" and pl["from-uri"] == "", "Abbruch ohne Name")

        # über den zentralen Push-Dienst: ebenso nur verschlüsselt
        schreiben("push.json", {"zentrale_url": "https://push.example.test", "schluessel": "cpz1.0123abcd." + "x" * 43})
        r = await c.get(base, params=p)
        wie, call = gesendet.pop()
        check(r.status_code == 200 and wie == "zentrale" and call["display-name"] == "" and call["from-uri"] == ""
              and pushenc.entschluesseln(K, "cid1", call["enc"])["display-name"] == "Jörg Müller",
              "Zentrale: nur verschlüsselt")
        r = await c.get(base, params={**p, "uid": ""})
        wie, call = gesendet.pop()
        check(not call.get("enc") and call["display-name"] == "" and call["from-uri"] == "", "Zentrale ohne Schlüssel: Name leer")
        # FCM: am Rand nie Klartext
        fcm_daten = []

        async def fcm(_token, data):
            fcm_daten.append(data)
            return 200, "{}"
        weiter.fcm = fcm
        r = await c.get(base, params={**p, "pn-provider": "fcm", "pn-prid": "f" * 40})
        check(r.status_code == 200 and fcm_daten and fcm_daten[-1]["from-uri"] == "" and fcm_daten[-1]["display-name"] == "",
              f"FCM über die Zentrale: ohne Name und Nummer ({r.status_code})")
    await runner.cleanup()

asyncio.run(main())
# ohne die Zeilen des Test-Clients (httpx)
log = "\n".join(z for z in protokoll.getvalue().splitlines() if not z.startswith("INFO:httpx:"))
check("Jörg" not in log and "0711999" not in log, "Name und Nummer nie im Protokoll")
check(not fehler, f"{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
