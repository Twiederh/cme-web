"""Push B4, Teil Relay: Name und Nummer verschlüsselt (AES-256-GCM, Schlüssel je Gerät)."""
import asyncio, base64, json, os, sys, tempfile
from pathlib import Path

DATA = tempfile.mkdtemp()
os.environ.update(RELAY_HTTP_PORT="18091", RELAY_LOCALPUSH_PORT="15071", RELAY_LOCALPUSH_SECRET="s3cret",
                  APNS_KEY_PATH="/nonexistent", RELAY_DATA_DIR=DATA)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "push-relay"))
import httpx
from aiohttp import web
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pushenc, relay

# --- Format und Rundweg ---
K = bytes(range(32))
KLAR = {"display-name": "Jörg Müller", "from-uri": "sip:0711@example.de"}
enc = pushenc.verschluesseln(K, "abc", KLAR)
roh = base64.b64decode(enc)
klartext = json.dumps(KLAR, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
assert len(roh) == 12 + len(klartext) + 16
assert pushenc.entschluesseln(K, "abc", enc) == KLAR
# unabhängige Gegenprobe des Formats (CryptoKit combined = nonce || Chiffrat || Tag)
fest = pushenc.verschluesseln(K, "abc", KLAR, nonce=bytes(12))
assert base64.b64decode(fest) == bytes(12) + AESGCM(K).encrypt(bytes(12), klartext, b"abc")
assert pushenc.entschluesseln(K, "abc", fest) == KLAR
for falsch in (lambda: pushenc.entschluesseln(K, "andere", enc),
               lambda: pushenc.entschluesseln(bytes(32), "abc", enc),
               lambda: pushenc.entschluesseln(K, "abc", "kein base64!"),
               lambda: pushenc.entschluesseln(K, "abc", base64.b64encode(b"kurz").decode())):
    try:
        falsch()
        raise AssertionError("ValueError erwartet")
    except ValueError:
        pass
assert pushenc.instanz_id('"<urn:uuid:0A1B2C3D-0000-4000-8000-ABCDEF012345>"') == "0a1b2c3d-0000-4000-8000-abcdef012345"
assert pushenc.instanz_id("<urn:uuid:0A1B2C3D-0000-4000-8000-ABCDEF012345>") == "0a1b2c3d-0000-4000-8000-abcdef012345"
assert pushenc.instanz_id("x") == "" and pushenc.instanz_id("") == ""

# --- GeraeteSchluessel ---
pfad = Path(DATA) / "zentrale" / "geraete.json"
gs = pushenc.GeraeteSchluessel(pfad)
assert gs.fuer("a") is None                      # Datei fehlt
pfad.parent.mkdir(parents=True)
pfad.write_text("{kaputt")
assert gs.fuer("a") is None and gs.fuer("a") is None   # kaputt: None
U = "0a1b2c3d-0000-4000-8000-abcdef012345"
pfad.write_text(json.dumps({U: base64.b64encode(K).decode()}))
os.utime(pfad, ns=(1, 2))                        # mtime sicher anders
assert gs.fuer(U) == K and gs.fuer("") is None and gs.fuer("fremd") is None

# --- Relay in-process mit APNs-Attrappe ---
TOK = "a" * 64
gesendet = []


async def main():
    cfg = relay.Config(); hub = relay.LocalPushHub(cfg); apns = relay.APNs(cfg)
    apns.keys.current = lambda: {"env": "production"}      # "konfiguriert"

    async def attrappe(token, call, sandbox):
        gesendet.append(relay.voip_payload(call))
        return 200, ""
    apns.send_voip = attrappe
    srv = await asyncio.start_server(hub.handle, "127.0.0.1", 15071)
    runner = web.AppRunner(relay.build_app(cfg, hub, apns)); await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 18091).start()
    base = "http://127.0.0.1:18091/push"
    p = {"type": "apple", "token": f"{TOK}:voip", "call-id": "cid1", "from-uri": "sip:0711@example.de",
         "from-name-hex": "Jörg Müller".encode().hex(), "uid": f'"<urn:uuid:{U.upper()}>"'}
    async with httpx.AsyncClient() as c:
        # verschlüsselt
        r = await c.get(base, params={**p, "enc": "1"})
        assert r.status_code == 200 and r.json() == {"delivered": "apns"}, r.text
        pl = gesendet.pop()
        assert "Jörg" not in json.dumps(pl, ensure_ascii=False) and "0711" not in json.dumps(pl)
        assert pl["display-name"] == "" and pl["from-uri"] == "" and pl["aps"]["loc-args"] == [""]
        assert pushenc.entschluesseln(K, "cid1", pl["enc"]) == {"display-name": "Jörg Müller",
                                                                  "from-uri": "sip:0711@example.de"}
        # enc=1, aber kein Schlüssel für die Instanz: Klartext wie ältere Apps, kein enc
        gesendet.clear()
        r = await c.get(base, params={**p, "enc": "1", "uid": '"<urn:uuid:11111111-1111-4111-8111-111111111111>"'})
        pl = gesendet.pop()
        assert pl["display-name"] == "Jörg Müller" and "enc" not in pl, pl   # test_enc_ohne_schluessel_klartext
        pfad.rename(pfad.with_name("weg.json"))
        r = await c.get(base, params={**p, "enc": "1"})
        pl = gesendet.pop()
        assert pl["display-name"] == "Jörg Müller" and "enc" not in pl, pl   # keine Datei
        pfad.with_name("weg.json").rename(pfad)
        # ohne enc-Parameter: Klartext
        r = await c.get(base, params=p)
        pl = gesendet.pop()
        assert pl["display-name"] == "Jörg Müller" and "enc" not in pl, pl
        # Abbruch-Push: nie verschlüsselt
        r = await c.get(base, params={**p, "enc": "1", "cancel": "1"})
        pl = gesendet.pop()
        assert pl["cancel"] is True and "enc" not in pl, pl

        # Local-Push-Gerät verbunden: Klartext
        rd, w = await asyncio.open_connection("127.0.0.1", 15071)
        w.write(json.dumps({"type": "hello", "token": TOK, "secret": "s3cret"}).encode() + b"\n"); await w.drain()
        await rd.readline()

        async def geraet():
            msg = json.loads(await rd.readline())
            got.append(msg)
            w.write(json.dumps({"type": "ack", "call-id": msg["call-id"]}).encode() + b"\n"); await w.drain()
        got = []
        t = asyncio.create_task(geraet())
        r = await c.get(base, params={**p, "enc": "1", "call-id": "cid2"})
        await t
        assert r.json() == {"delivered": "local-push"} and not gesendet, r.text
        assert got[0].get("display-name") == "Jörg Müller" and "enc" not in got[0], got
        w.close()
    await runner.cleanup(); srv.close()
asyncio.run(main())
print("ok")
