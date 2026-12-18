"""Test der Statusseite (setupstatus.py) ohne Router und Netz. Start: python3 tests/test_setupstatus.py"""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import setupstatus as S


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


HOST = "10.0.0.5"
ENV = {"CME_HOST": "10.0.0.4", "CME_USER": "u", "CME_PASSWORD": "p", "VM_HOST_IP": HOST, "VM_AMI_SECRET": "s",
       "SIP_DOMAIN": "cme.local", "CME_WEB_PASS": "x", "SIP_GW_NAME": "gw.example.de", "SIP_PUBLIC_DOMAIN": "example.de",
       "CME_PUBLIC_URL": "https://cme.example.de"}

FULL = r"""
voice service voip
 ip address trusted list
  ipv4 217.10.64.0 255.255.240.0
  ipv4 10.0.0.0 255.255.255.0
 allow-connections sip to sip
voice class codec 3
 codec preference 1 g722-64
 codec preference 2 g711alaw
voice class uri sipgate sip
 host dns:sipgate.de
voice class uri 8999 sip
 pattern 10\.0\.0\.5:5060
voice class uri KAMAILIOEXT sip
 pattern 10\.0\.0\.5:5066
voice class uri JITSI sip
 pattern 10\.0\.0\.5:5068
dial-peer voice 1 voip
 session target dns:sipconnect.sipgate.de
 voice-class sip tenant 1
 media-class 8999
dial-peer voice 2 voip
 incoming uri via sipgate
 media-class 8999
dial-peer voice 100 voip
 session target sip-server
 voice-class sip tenant 100
dial-peer voice 8000 voip
 destination-pattern 8000
 session target ipv4:10.0.0.5:5060
dial-peer voice 8191 voip
 incoming uri via 8999
dial-peer voice 5066 voip
 incoming uri via KAMAILIOEXT
 voice-class codec 3
dial-peer voice 5067 voip
 destination-pattern *9........
 session target ipv4:10.0.0.5:5066
dial-peer voice 8890 voip
 incoming uri via JITSI
dial-peer voice 8801 voip
 destination-pattern 8888
 session target ipv4:10.0.0.5:5068
"""

by = lambda rows: {r["id"]: r for r in rows}

# Alles eingerichtet
r = by(S.evaluate(ENV, FULL, apns=True, cert={"names": ["gw.example.de"], "days": 60, "issuer": "LE"},
                  dns={"all_ok": True, "domains": [{}], "gateway": "gw.example.de", "gateway_ips": ["1.2.3.4"]}))
for k in ("env", "cme", "cert", "dns", "apns", "cme-trusted", "cme-codec", "cme-voicemail", "cme-ext", "cme-callback", "cme-jitsi"):
    check(r[k]["state"] == "ok", f"{k} ok ({r[k]['detail']})")
check(r["cme-trusted"]["detail"].startswith(HOST), "Trusted über das Netz 10.0.0.0/24 erkannt")
check(r["cme-trunks"]["state"] == "info" and "ohne: 100" in r["cme-trunks"]["detail"]
      and "8191" not in r["cme-trunks"]["detail"], "Trunks: Webex ohne media-class, Asterisk-Dial-Peer kein Trunk")
check(not any(x.get("fix") for x in r.values()), "nichts einzurichten")
check(r["router"]["state"] == "manual" and "UDP 5060 → 5067" in r["router"]["detail"], "Router: Anleitung mit Ports")

# Leere CME
EMPTY = "voice service voip\n allow-connections sip to sip\ndial-peer voice 1 voip\n session target dns:x\n"
r = by(S.evaluate(ENV, EMPTY))
for k in ("cme-trusted", "cme-codec", "cme-ext", "cme-callback"):
    check(r[k]["state"] == "bad" and r[k].get("fix"), f"{k} fehlt, Einrichten angeboten")
check(r["cme-voicemail"]["state"] == "warn" and r["cme-voicemail"]["tab"] == "voicemail", "Voicemail: Verweis auf den Tab")
check(r["cme-jitsi"]["state"] == "off" and r["cme-trunks"]["state"] == "off", "Jitsi und Aufzeichnung aus")
check(r["cert"]["state"] == "bad" and r["apns"]["state"] == "bad", "Zertifikat und APNs fehlen")

ext = S.fix_lines("cme-ext", EMPTY, ENV)
check(ext[:4] == S.CODEC_LINES, "Codec-Klasse 3 wird mit angelegt, wenn sie fehlt")
check("voice class uri KAMAILIOEXT sip" in ext and r" pattern 10\.0\.0\.5:5066" in ext
      and "dial-peer voice 5066 voip" in ext and " incoming uri via KAMAILIOEXT" in ext, "Anrufe von draußen")
cb = S.fix_lines("cme-callback", FULL.replace("*9........", "12345"), ENV)
check(cb[0] == "dial-peer voice 5068 voip" and " session target ipv4:10.0.0.5:5066" in cb
      and " destination-pattern *9........" in cb, "Rückruf: nächster freier Tag, Ziel Kamailio")
check(S.fix_lines("cme-trusted", EMPTY, ENV) == ["voice service voip", " ip address trusted list", f"  ipv4 {HOST}"],
      "Trusted-Liste")

# Anderer Name belegt, andere IP: eigene URI-Klasse
other = FULL.replace(HOST.replace(".", r"\."), r"10\.9\.9\.9")
lines = S.fix_lines("cme-ext", other, ENV)
check("voice class uri KAMAILIOEXT2 sip" in lines and "dial-peer voice 5068 voip" in lines
      and not any(l.startswith("voice class codec") for l in lines), "KAMAILIOEXT belegt -> KAMAILIOEXT2, freier Tag")

# Rückruf-Dial-Peer mit falschem Ziel: Hinweis, nicht überschreiben
wrong = FULL.replace("session target ipv4:10.0.0.5:5066", "session target ipv4:10.0.0.7:5066")
check(by(S.evaluate(ENV, wrong))["cme-callback"]["state"] == "warn", "Rückruf mit falschem Ziel -> prüfen")
try:
    S.fix_lines("cme-callback", wrong, ENV)
    check(False, "Rückruf doppelt")
except ValueError:
    check(True, "kein zweiter *9-Dial-Peer")
try:
    S.fix_lines("cme-codec", FULL, ENV)
    check(False, "Codec überschrieben")
except ValueError:
    check(True, "vorhandene Codec-Klasse 3 bleibt")

# Ohne Zugang von außen
noext = {k: v for k, v in ENV.items() if k not in ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN")}
r = by(S.evaluate(noext, EMPTY))
check(all(r[k]["state"] == "off" for k in ("cme-ext", "cme-callback", "cert", "dns", "router", "proxy")), "von außen: alles aus")
check(r["env"]["state"] == "info", "Umgebung: Hinweis auf leere Werte für draußen")

# Umgebung und Anmeldung
check(S.env_check({})["state"] == "bad", "leere Umgebung")
check(S.env_check({**ENV, "OIDC_PROVIDERS": "pocketid"})["state"] == "warn", "OIDC ohne CME_SECRET_KEY")
o = S.oidc_row({**ENV, "OIDC_PROVIDERS": "pocketid, authentik"})
check(o["state"] == "manual" and "https://cme.example.de/auth/callback/authentik" in o["detail"], "Redirect-URIs")
check(S.oidc_row({})["state"] == "bad", "ohne Anmeldung")

# Zertifikat
check(S.cert_row(ENV, {"names": ["other.de"], "days": 80})["state"] == "bad", "Zertifikat auf falschen Namen")
check(S.cert_row(ENV, {"names": ["gw.example.de"], "days": 10})["state"] == "warn", "Zertifikat läuft bald ab")

# Verbindung zur CME fehlgeschlagen: keine CME-Zeilen
r = by(S.evaluate(ENV, None, "TimeoutError: x"))
check(r["cme"]["state"] == "bad" and "cme-ext" not in r, "ohne running-config keine CME-Prüfung")

# Betrieb ohne CME (evaluate_anlage)
try:
    import flask  # noqa: F401
    ohne_flask = False
except ImportError:
    ohne_flask = True
if not ohne_flask:
    G = 1024 ** 3
    LEI = {"id": 1, "name": "Amt", "kennwort_lesbar": True, "minuten": 60, "gerufen": "fest", "transport": "tls", "ausland": 0}
    STO = {"id": 1, "name": "Haus", "notruf_leitung": 1}

    def ea(**kw):
        a = dict(env={"VM_SMTP_HOST": "m", "VM_SMTP_USER": "u"}, cert={"days": 80, "issuer": "LE"}, name="gw.example.de",
                 dns=("", ""), leitungen=[LEI], zustand={1: "angemeldet"}, standorte=[STO], intern=False, apns=True,
                 agent={"version": "0123456789abcdef"}, agent_fehler="", frei=10 * G, abgeschlossen=True)
        a.update(kw)
        return {r["id"]: r for r in S.evaluate_anlage(**a)}

    r = ea()
    check(list(r) == ["einrichtung", "cert", "dns", "ports", "leitung", "notruf", "push", "smtp", "agent", "platz"], "Reihenfolge")
    check(all(x["state"] in ("ok", "off") for x in r.values()) and r["ports"]["state"] == "off", "alles in Ordnung")
    check(r["agent"]["detail"] == "Version 0123456", "Agent: Version")
    check(not [i for i in r if i.startswith("standort_")], "ohne standorte_status keine Standort-Zeile")
    J = 1_800_000_000.0
    def sz(**kw):
        z = dict(id=2, name="Lager", tunnel="ok", handshake=20.0, abruf="ok", zuletzt=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(J - 12)),
                 geraete=3, notruf=True, seit=None)
        z.update(kw)
        return ea(standorte_status=[z], jetzt=J)["standort_2"]
    x = sz()
    check(x["state"] == "ok" and x["area"] == "Standorte" and x["title"] == "Standort Lager" and x["tab"] == "einstellungen"
          and x["detail"] == "Tunnel steht, Abruf vor 12 s, 3 Geräte angemeldet.", "Standort OK")
    x = sz(notruf=False)
    check(x["state"] == "warn" and "Bei Internetausfall kein Notruf: keine Notrufleitung am Standort." in x["detail"]
          and x["detail"].startswith("Tunnel steht"), "Standort ohne Notrufleitung -> WARN")
    check(sz(tunnel="weg", seit=J - 599)["state"] == "warn", "Tunnel weg 599 s -> WARN")
    check(sz(tunnel="weg", seit=J - 600)["state"] == "bad", "Tunnel weg 600 s -> BAD")
    x = sz(tunnel="unbekannt")
    check(x["state"] == "bad" and "Dienst wg meldet keinen Stand." in x["detail"] and "Tunnel steht" not in x["detail"], "wg unbekannt -> BAD, nie „Tunnel steht“")
    check(sz(abruf="nie", zuletzt=None)["state"] == "warn", "Tunnel ok, nie abgerufen -> WARN")
    check("Geräte unbekannt" in sz(geraete=None)["detail"], "Geräte unbekannt")
    x = sz(tunnel="fehler")
    check(x["state"] == "bad" and "nicht lesbar" in x["detail"], "Sammeln gescheitert -> BAD je Standort")
    # Rand-Proxy: Zeile rand (Tab Rand-Proxy) statt standort_<id>
    def rz(**kw):
        z = dict(id=5, name="Rand", art="rand", tunnel="ok", handshake=20.0, abruf="ok", geraete=3, notruf=False, seit=None,
                 zuletzt=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(J - 12)),
                 rand={"notbetrieb": False, "leitungen": [{"id": 7, "name": "Easybell", "anbieter": True, "ersatz_aktiv": False}]})
        z.update(kw)
        rows = ea(standorte_status=[z], jetzt=J)
        check("standort_5" not in rows, "Rand ohne Zeile standort_<id>")
        return rows["rand"]
    x = rz()
    check(x["state"] == "ok" and x["tab"] == "rand" and x["title"] == "Rand-Proxy Rand" and "Alle Leitungen am Rand angemeldet." in x["detail"],
          f"Rand OK {x}")
    x = rz(rand={"notbetrieb": False, "leitungen": [{"id": 7, "name": "Easybell", "anbieter": False, "ersatz_aktiv": False}]})
    check(x["state"] == "warn" and "Beim Anbieter nicht angemeldet: Easybell." in x["detail"], "Leitung beim Anbieter nicht angemeldet -> WARN")
    x = rz(rand={"notbetrieb": None, "leitungen": [{"id": 7, "name": "Easybell", "anbieter": None, "ersatz_aktiv": False}]})
    check(x["state"] == "ok" and "1 Leitung(en) ohne Meldung des Rands." in x["detail"], "ältere Fassung des Rands: ohne Meldung, kein Fehler")
    x = rz(tunnel="weg", seit=J - 700, rand={"leitungen": [{"id": 7, "name": "E", "anbieter": None, "ersatz_aktiv": True}]})
    check(x["state"] == "bad" and "Ersatz Zentrale" in x["detail"], "Tunnel lange weg mit Ersatz -> BAD")
    check(rz(tunnel="unbekannt")["state"] == "bad", "Rand: wg unbekannt -> BAD")
    check(rz(rand={"notbetrieb": True, "leitungen": []})["state"] == "warn", "Rand meldet Notbetrieb -> WARN")
    x = ea(standorte_status=[{"id": 0, "name": "", "tunnel": "fehler", "notruf": True}], jetzt=J)["standorte"]
    check(x["state"] == "bad" and x["detail"] == "Zustand nicht lesbar.", "Liste nicht lesbar -> eine BAD-Zeile")
    x = ea(abgeschlossen=False)["einrichtung"]
    check(x["state"] == "info" and x["link"] == "/einrichtung", "Einrichtung offen -> INFO mit Link")
    check("link" not in r["einrichtung"], "kein Link, wenn abgeschlossen")
    check(ea(cert=None)["cert"]["state"] == "warn" and ea(cert=None)["cert"]["detail"] ==
          "Noch kein Zertifikat: Der Browser warnt, Apps erreichen die Anlage von außen nicht.", "Zertifikat fehlt")
    check(ea(cert={"days": -1})["cert"]["state"] == "bad", "Zertifikat abgelaufen")
    check(ea(cert={"days": 20})["cert"]["state"] == "warn" and ea(cert={"days": 21})["cert"]["state"] == "ok", "Zertifikat Grenze 21")
    x = ea(name="")["dns"]
    check(x["state"] == "info" and x["detail"] == "Noch kein Name eingerichtet.", "ohne Name")
    x = ea(dns=("gw.example.de ist nicht auflösbar (kein A-Eintrag).", ""))["dns"]
    check(x["state"] == "warn" and "nicht auflösbar" in x["detail"], "DNS-Warnung")
    check(ea(dns=None)["dns"]["state"] == "info", "DNS nicht geprüft")
    check(r["ports"]["detail"] == "Prüfung von außen braucht den zentralen Push-Dienst als Gegenstelle (kein Schlüssel eingetragen).",
          "Ports ohne Schlüssel")
    x = ea(leitungen=[], standorte=[], intern=True)
    check(x["leitung"]["state"] == "warn" and x["leitung"]["detail"] ==
          "Nur intern eingerichtet: keine Leitung nach draußen, 110 und 112 gehen nicht.", "nur intern")
    check(ea(leitungen=[], standorte=[])["leitung"]["state"] == "bad", "keine Leitung")
    for z in ("abgelehnt", "nicht erreichbar"):
        x = ea(zustand={1: z})
        check(x["leitung"]["state"] == "bad" and x["leitung"]["detail"] == f"Leitung Amt: {z}.", f"Leitung {z}")
        check(x["notruf"]["state"] == "bad", f"Notrufleitung {z}")
    check(ea(zustand={1: "meldet sich an"})["leitung"]["state"] == "ok", "meldet sich an ist kein Ausfall")
    x = ea(standorte=[{**STO, "notruf_leitung": None}])["notruf"]
    check(x["state"] == "bad" and "keine Notrufleitung" in x["detail"], "Standort ohne Notrufleitung")
    check(ea(zustand={})["notruf"]["state"] == "warn" and "unbekannt" in ea(zustand={})["notruf"]["detail"], "Zustand unbekannt -> WARN")
    check(r["notruf"]["state"] == "ok", "Notruf in Ordnung")
    x = ea(leitungen=[{**LEI, "kennwort_lesbar": False}])["leitung"]
    check(x["state"] == "bad" and "Kennwort" in x["detail"], "Kennwort nicht lesbar")
    check(ea(dns=("", "gw.example.de: öffentliche Adresse"))["dns"]["hint"] == "gw.example.de: öffentliche Adresse", "DNS-Hinweis")
    check(ea(cert={"days": 0})["cert"]["state"] == "warn", "Zertifikat Tag 0")
    check([ea(frei=v)["platz"]["state"] for v in (2 * G - 1, 2 * G, 5 * G - 1, 5 * G)] == ["bad", "warn", "warn", "ok"], "Platzgrenzen")
    check(ea(apns=False)["push"]["state"] == "info", "ohne APNs")
    check(ea(env={"VM_SMTP_HOST": "m"})["smtp"]["state"] == "info" and r["smtp"]["state"] == "ok", "SMTP")
    check(ea(agent=None)["agent"]["state"] == "off", "ohne Agent")
    x = ea(agent=None, agent_fehler="Der Dienste-Agent ist nicht erreichbar.")["agent"]
    check(x["state"] == "bad" and "nicht erreichbar" in x["detail"], "Agent-Fehler")
    check([ea(frei=v)["platz"]["state"] for v in (None, G, 3 * G, 6 * G)] == ["info", "bad", "warn", "ok"], "Platz")

    # Zentraler Push-Dienst (zentrale = Wache.zustand(), None ohne Schlüssel)
    check(ea(apns=False)["push"]["detail"] == "Kein APNs-Schlüssel: iPhones klingeln nur, solange die App läuft.",
          "ohne Zentrale: Push wie bisher")
    check("push_zentrale" not in r, "ohne Schlüssel keine Zeile Zentraler Push-Dienst")
    Z = {"ok": None, "seit": None, "fehler": "", "gemeldet": False, "erreichbar": None}
    x = ea(zentrale=Z, jetzt=1000)
    check(list(x) == ["einrichtung", "cert", "dns", "ports", "leitung", "notruf", "push", "push_zentrale", "smtp", "agent",
                      "platz"], "mit Schlüssel: Zeile push_zentrale direkt nach push")
    check(x["push_zentrale"]["title"] == "Zentraler Push-Dienst" and x["push_zentrale"]["state"] == "info"
          and x["push_zentrale"]["detail"] == "Noch nicht geprüft.", "Zentrale noch nicht geprüft")
    check(x["push"]["state"] == "ok" and x["push"]["detail"] == "Schlüssel ist hochgeladen.", "APNs geht vor")
    x = ea(apns=False, zentrale=Z, jetzt=1000)["push"]
    check(x["state"] == "ok" and x["detail"] == "Über den zentralen Push-Dienst.", "Push über die Zentrale")
    x = ea(zentrale={**Z, "ok": True, "seit": 10}, jetzt=1000)["push_zentrale"]
    check(x["state"] == "ok" and x["detail"] == "Erreichbar.", "Zentrale erreichbar")
    import time as _t
    seit = 1_700_000_000
    aus = {**Z, "ok": False, "seit": seit, "fehler": "HTTP 503"}
    x = ea(zentrale=aus, jetzt=seit + 599)["push_zentrale"]
    check(x["state"] == "warn", f"Zentrale 599 s weg: WARN ({x})")
    hhmm = _t.strftime("%H:%M", _t.localtime(seit))
    for dt in (600, 7200):
        x = ea(zentrale=aus, jetzt=seit + dt)["push_zentrale"]
        check(x["state"] == "bad" and x["detail"] == f"Seit {hhmm} nicht erreichbar: HTTP 503", f"Zentrale {dt} s weg: BAD ({x})")
    gesperrt = {**aus, "fehler": "Schlüssel ungültig oder gesperrt"}
    x = ea(zentrale=gesperrt, jetzt=seit + 10)["push_zentrale"]
    check(x["state"] == "warn" and x["detail"] == f"Seit {hhmm} Schlüssel ungültig oder gesperrt", f"Schlüssel gesperrt: WARN ({x})")
    x = ea(zentrale=gesperrt, jetzt=seit + 600)["push_zentrale"]
    check(x["state"] == "bad", f"Schlüssel gesperrt 600 s: BAD ({x})")
    x = ea(zentrale=Z, jetzt=1000)["ports"]
    check(x["state"] == "info" and x["detail"] == "Noch nicht geprüft.", "Ports noch nicht geprüft")
    offen = {"80": True, "443": True, "5060": True, "5061": True}
    x = ea(zentrale={**Z, "erreichbar": {"ip": "203.0.113.7", "ports": offen, "zeit": 5}}, jetzt=1000)["ports"]
    check(x["state"] == "ok" and x["detail"] == "Von 203.0.113.7 aus erreichbar: TCP 80, 443, 5060, 5061.", f"Ports offen ({x})")
    zu = {**offen, "5060": False, "443": False}
    x = ea(zentrale={**Z, "erreichbar": {"ip": "203.0.113.7", "ports": zu, "zeit": 5}}, jetzt=1000)["ports"]
    check(x["state"] == "warn" and x["detail"] ==
          "Von 203.0.113.7 aus nicht erreichbar: TCP 443, 5060. Portweiterleitung im Router prüfen.", f"Ports zu ({x})")

# Web-Teil (nur mit Flask, z. B. im Container cme-web)
try:
    import flask  # noqa: F401
except ImportError:
    print("Flask fehlt – Web-Teil übersprungen")
    flask = None
if flask:
    import tempfile
    d = tempfile.mkdtemp()
    os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", **ENV)
    import cme_web
    c = cme_web.create_app(cme_web.DemoRouter()).test_client()
    j = c.get("/api/setup").get_json()
    check(j["ok"] and {"env", "cme", "router", "oidc"} <= {x["id"] for x in j["rows"]}, "GET /api/setup")
    check(c.get("/static/setup.js").status_code == 200, "setup.js wird ausgeliefert")
    fixable = [x["id"] for x in j["rows"] if x.get("fix")]
    print("  Demo-CME, einzurichten:", fixable)
    j = c.post("/api/setup/fix/cme-trusted", json={}).get_json()
    check(j["ok"] and j["config"][-1] == f"  ipv4 {HOST}", "Vorschau ohne Übernehmen")
    check(c.post("/api/setup/fix/gibtsnicht", json={}).status_code == 400, "unbekannter Schritt -> 400")
print("alles ok")
