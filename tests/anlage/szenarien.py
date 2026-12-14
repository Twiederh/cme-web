#!/usr/bin/env python3
"""Automatische Abläufe mit Test-Telefonen auf der Testanlage. Aufruf: tests/anlage/los.sh [S1 S2 …]

Exit 1, wenn ein Ablauf scheitert.
  python3 szenarien.py --anrufen 21 [s]  Gegenstelle 22 für Tests mit echten Geräten, legt s Sekunden nach dem
                                         Annehmen auf
  python3 szenarien.py --annehmen s      22 (400 Hz) und 23 (800 Hz) nehmen s Sekunden lang Anrufe an
"""
import os
import sys
import time

from einrichten import HOST_IP, einrichten, ruf
from sipclient import Phone, replaces

DOMAIN = os.environ["SIP_DOMAIN"]
DEVICES: dict = {}
KEY = ""
TONES = {"LABa": 0x11, "LABb": 0x22, "LABc": 0x33, "LABd": 0x44, "LABgig": 0x66}
SCENARIOS = {}


class Fehler(Exception):
    pass


def check(ok, text: str) -> None:
    if not ok:
        raise Fehler(text)


def scenario(f):
    SCENARIOS[f.__name__.split("_")[0].upper()] = f
    return f


class Lab:
    def __init__(self):
        self.phones = []

    def phone(self, name: str, app: str = "") -> Phone:
        number, password = DEVICES[name]
        p = Phone(name, number, password, (HOST_IP, 5062), DOMAIN, HOST_IP, 0, TONES[name])
        p.app = app
        self.phones.append(p)
        status = p.register()
        check(status == 200, f"{name} nicht angemeldet ({status})")
        return p

    def close(self):
        for p in self.phones:
            p.close()


def connect(caller: Phone, callee: Phone, number: str = "", pause: float = 0.3):
    """caller ruft an, callee nimmt an; Ergebnis: (Gespräch beim Anrufer, Gespräch beim Angerufenen)"""
    out = caller.call(number or callee.number)
    inc = callee.wait_incoming()
    check(inc, f"{callee.device} klingelt nicht (Status {out.status})")
    time.sleep(pause)
    inc.answer()
    check(out.wait_state("up"), f"{caller.device} nicht verbunden ({out.state}, {out.status})")
    return out, inc


def hoeren_sich(x, y, text: str = "") -> None:
    for d, other in ((x, y), (y, x)):
        got = d.hears()
        check(got == {other.phone.tone}, f"{text}{d.phone.device} hört {sorted(got)} statt {other.phone.device}")


def halten(d) -> None:
    status = d.hold()
    check(status == 200, f"Halten: {status}")
    time.sleep(0.8)


@scenario
def s1_interner_anruf(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc, da = connect(c, a)
    hoeren_sich(dc, da)
    dc.hangup()
    check(da.wait_state("ended"), "LABa klingelt oder spricht nach dem Auflegen weiter")


@scenario
def s2_gemeinsames_klingeln(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    dc = c.call("21")
    da, db = a.wait_incoming(), b.wait_incoming()
    check(da and db, "nicht beide Geräte klingeln")
    db.answer()
    check(dc.wait_state("up"), "nicht verbunden")
    check(da.wait_state("ended", 2), "LABa klingelt nach dem Annehmen weiter")
    hoeren_sich(dc, db)


@scenario
def s3_halten(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc, da = connect(c, a)
    hoeren_sich(dc, da)
    halten(da)
    check(dc.hears(1) == set(), "LABc hört LABa trotz Halten")
    check(da.resume() == 200, "Fortsetzen abgelehnt")
    hoeren_sich(dc, da, "nach dem Fortsetzen: ")


def uebernommen(d, holder, peer) -> None:
    check(d.wait_state("up"), f"Übernehmen: {d.state}, Status {d.status}")
    check(holder.wait_state("ended"), "das haltende Gerät hat das Gespräch noch")
    hoeren_sich(d, peer, "nach dem Übernehmen: ")
    check(peer.state == "up" and peer.phone.incoming.empty(), "die Gegenstelle hat ein neues Gespräch bekommen")


def beide_richtungen(lab, holen) -> None:
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for ein in (True, False):
        if ein:
            dc, da = connect(c, a)
            ring = b.wait_incoming(1)
            check(ring, "LABb klingelt nicht")
            check(ring.wait_state("ended"), f"LABb klingelt weiter ({ring.state})")
        else:
            da, dc = connect(a, c)
        halten(da)
        try:
            uebernommen(holen(b, da), da, dc)
        except Fehler as e:
            raise Fehler(("eingehend: " if ein else "ausgehend: ") + str(e)) from None
        dc.hangup()


@scenario
def s4_uebernehmen(lab):
    beide_richtungen(lab, lambda b, da: b.call("22", replaces(da, "rfc")))


@scenario
def s6_fremde_nummer(lab):
    a, d, c = lab.phone("LABa"), lab.phone("LABd"), lab.phone("LABc")
    da, _ = connect(a, c)
    halten(da)
    dd = d.call("22", replaces(da, "rfc"))
    check(dd.wait_state("ended", 3), "23 hat das gehaltene Gespräch der 21 bekommen")
    check(dd.status == 403, f"Status {dd.status} statt 403")
    # Ein einzelnes CR ist für Asterisk ein Zeilenende, für Kamailio nicht: Replaces versteckt in einer anderen Kopfzeile
    for davor in ("x", "x\0"):
        dd = d.call("22", extra=(f"Subject: {davor}\rReplaces: {replaces(da, 'rfc')}",))
        check(not dd.wait_state("up", 2), f"23 hat das Gespräch der 21 mit verstecktem Replaces bekommen ({davor!r})")
        dd.hangup()
    check(da.state == "held", "abgelehnt, aber LABa hat das Gespräch verloren")


@scenario
def s7_anrufer_weg(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    da, dc = connect(a, c)
    halten(da)
    dc.hangup()
    check(da.wait_state("ended"), "LABa hält ein totes Gespräch")
    db = b.call("22", replaces(da, "rfc"))
    check(db.wait_state("ended"), f"LABb hat ein totes Gespräch ({db.state})")
    check(db.status in (481, 486, 603), f"Status {db.status}")
    return f"ok, Status {db.status}"


@scenario
def s8_holen_mit_stern8(lab):
    beide_richtungen(lab, lambda b, da: b.call("*8"))


@scenario
def s9_mehrfach(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    da, dc = connect(a, c)
    for runde in (1, 2):
        halten(da)
        db = b.call("22", replaces(da, "rfc"))
        uebernommen(db, da, dc)
        halten(db)
        da = a.call("*8")
        uebernommen(da, db, dc)


@scenario
def s10_zwei_gehaltene(lab):
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    da1, dc = connect(a, c)
    halten(da1)
    da2, dd = connect(a, d)
    halten(da2)
    db = b.call("*8")
    uebernommen(db, da2, dd)
    db.hangup()
    time.sleep(0.5)
    uebernommen(b.call("*8"), da1, dc)


@scenario
def s11_eigene_nummer(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    da, db = connect(a, b, "21")
    hoeren_sich(da, db)
    check(not a.wait_incoming(0.1), "das anrufende Gerät klingelt selbst")
    halten(db)
    uebernommen(b.call("*8"), db, da)


def events(since: int, wait: int) -> dict:
    return ruf("GET", f"/client/v1/events?ext=21&since={since}&wait={wait}", schluessel=KEY)


@scenario
def s12_wie_die_apps(lab):
    """Übernehmen mit den Angaben aus cme-web, zusammengesetzt wie in SIPManager.takeOver (App unverändert)"""
    last = events(0, 0)["last"]

    def holen(b, da):
        nonlocal last
        r = events(last, 5)
        last = r["last"]
        held = [e for e in r["events"] if e["type"] == "held"]
        check(len(held) == 1 and held[0]["callId"] == da.call_id, f"Ereignisse: {r['events']}")
        e = held[0]
        check(e["remoteName"] == "Küche", f"Name der Gegenstelle: {e['remoteName']!r}")
        d = b.call(e["remoteURI"][4:].split("@")[0], f"{e['callId']};to-tag={e['localTag']};from-tag={e['remoteTag']}")
        check(d.wait_state("up"), f"Status {d.status}")
        r = events(last, 5)
        last = r["last"]
        check([x["type"] for x in r["events"]] == ["heldEnd"], f"kein Ende gemeldet: {r['events']}")
        return d
    beide_richtungen(lab, holen)


@scenario
def s13_stern8_mit_falscher_nummer(lab):
    """23 gibt sich bei *8 per P-Asserted-Identity als 21 aus"""
    a, d, c = lab.phone("LABa"), lab.phone("LABd"), lab.phone("LABc")
    da, _ = connect(a, c)
    halten(da)
    ehrlich = d.call("*8")
    check(ehrlich.wait_state("ended"), "23 bekommt das Gespräch der 21 schon ohne Fälschung")
    for h in ("P-Asserted-Identity: <sip:21@anlage.test>", "Remote-Party-ID: <sip:21@anlage.test>;party=calling;screen=yes"):
        dd = d.call("*8", extra=(h,))
        check(dd.wait_state("ended", 3), f"23 hat mit {h.split(':')[0]} das gehaltene Gespräch der 21 bekommen")
    check(da.state == "held", "abgelehnt, aber LABa hat das Gespräch verloren")


@scenario
def s14_freizeichen(lab):
    """hört der Anrufer ein Freizeichen (180)?"""
    c, a = lab.phone("LABc"), lab.phone("LABa")
    erg = []
    for n in (1, 2):
        if n == 2:
            lab.phone("LABb")
        d = c.call("21")
        check(a.wait_incoming(), "LABa klingelt nicht")
        time.sleep(1)
        erg.append(180 in d.provisional or 183 in d.provisional)
        d.hangup()
        time.sleep(1)
    check(all(erg), f"Freizeichen bei einem Gerät {'ja' if erg[0] else 'nein'}, bei zwei {'ja' if erg[1] else 'nein'}")


@scenario
def s15_annehmen_ohne_pause(lab):
    """200 sofort nach dem INVITE: Das andere Gerät muss trotzdem aufhören zu klingeln"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for runde in range(5):
        dc, _ = connect(c, a, pause=0)
        ring = b.wait_incoming(1)
        check(ring is None or ring.wait_state("ended", 2), f"LABb klingelt weiter (Runde {runde + 1})")
        dc.hangup()


@scenario
def s16_weiterverbinden(lab):
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    da, dc = connect(a, c)
    halten(da)
    # 23 will das gehaltene Gespräch der 21 über sein eigenes Gespräch holen
    b = lab.phone("LABb")
    dd, _ = connect(d, b, "21")
    status = dd.refer("22", replaces(da, "rfc"))
    check(status == 403, f"fremdes REFER: Status {status} statt 403")
    for davor in ("X=%01&", "X=%FF&", "X=%zz&"):      # lässt sich nicht entschlüsseln
        status = dd.refer("22", replaces(da, "rfc"), davor)
        check(status == 403, f"fremdes REFER mit {davor}: Status {status} statt 403")
    check(da.state == "held" and dc.state == "up", "das gehaltene Gespräch der 21 ist verloren")
    dd.hangup()
    # 21 verbindet ihre eigenen Gespräche
    da2, dd2 = connect(a, d)
    halten(da2)
    status = da2.refer("22", replaces(da, "rfc"))
    check(status == 202, f"eigenes REFER: Status {status} statt 202")
    check(da.wait_state("ended"), "LABa hält das verbundene Gespräch noch")
    ende = time.time() + 2
    while da2.refer_status < 200 and time.time() < ende:
        time.sleep(0.05)
    check(da2.refer_status == 200, f"Weiterverbinden gemeldet als {da2.refer_status}")
    da2.hangup()                     # macht nach RFC 5589 das weiterverbindende Gerät selbst
    hoeren_sich(dc, dd2, "nach dem Verbinden: ")


@scenario
def s17_gruppe(lab):
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    dd = d.call("30")
    ra, rc = a.wait_incoming(), c.wait_incoming()
    check(ra and rc, "nicht beide Nummern der Gruppe klingeln")
    time.sleep(0.3)
    rc.answer()
    check(dd.wait_state("up"), f"nicht verbunden ({dd.status})")
    check(ra.wait_state("ended", 2), "21 klingelt nach dem Annehmen weiter")
    hoeren_sich(dd, rc)


@scenario
def s18_neustart_asterisk(lab):
    """Asterisk stürzt ab und startet neu, während gehalten wird: Mitteilung verschwindet, danach geht alles wieder"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    last = events(0, 0)["last"]
    da, _ = connect(a, c)
    halten(da)
    r = events(last, 6)
    check([e["type"] for e in r["events"]] == ["held"], f"nicht gemeldet: {r['events']}")
    print("NEUSTART", flush=True)                 # los.sh beendet den Container hart und startet ihn neu
    start = time.time()
    while True:
        r = events(r["last"], 5)
        if r["events"]:
            break
        check(time.time() - start < 25, "kein Ende gemeldet")
    check([e["type"] for e in r["events"]] == ["heldEnd"], f"Ereignisse: {r['events']}")
    dauer = time.time() - start
    leer = b.call("*8")
    check(leer.wait_state("ended") and 400 <= leer.status < 500, f"*8 ohne gehaltenes Gespräch: {leer.state}, {leer.status}")
    while a.incoming.qsize():
        a.incoming.get()
    dc, da2 = connect(c, a)
    hoeren_sich(dc, da2, "nach dem Neustart: ")
    return f"ok, Ende gemeldet nach {dauer:.0f} s"


def neustart(lab, d, c) -> None:
    """Asterisk hart neu starten und warten, bis Anrufe wieder gehen"""
    print("NEUSTART", flush=True)
    time.sleep(3)
    for _ in range(20):
        x = d.call("99")
        x.wait_state("ended", 3)
        if x.status == 404:
            return
        time.sleep(1)
    raise Fehler("Asterisk kommt nicht wieder")


@scenario
def s22_neustart_ohne_cme_web(lab):
    """Asterisk stürzt ab, während cme-web weg ist: *8 darf danach kein fremdes Gespräch holen. Die Kanalnamen beginnen
    nach dem Neustart wieder von vorn, ein alter Eintrag zeigte deshalb auf das nächste Gespräch."""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    neustart(lab, d, c)
    for _ in range(20):                           # cme-web hat Asterisk wieder
        if not ruf("GET", "/api/anlage")["meldung"]:
            break
        time.sleep(1)
    time.sleep(3)
    da, _ = connect(a, c)
    halten(da)
    print("WEBAUS", flush=True)
    time.sleep(3)
    neustart(lab, d, c)
    while c.incoming.qsize():
        c.incoming.get()
    dd, dc = connect(d, c)
    db = b.call("*8")
    geholt = db.wait_state("up", 3)
    noch = dd.state == "up" and dc.state == "up"
    print("WEBAN", flush=True)
    for _ in range(40):
        try:
            ruf("GET", "/api/anlage")
            break
        except (OSError, RuntimeError):
            time.sleep(1)
    check(not geholt and noch, "21 hat mit *8 das Gespräch von 22 und 23 bekommen")


@scenario
def s23_kennwort_der_telefone(lab):
    """Der App-Schlüssel (steckt in jedem QR-Code) gibt keine Zugangsdaten von Tischtelefonen her"""
    i = ruf("GET", "/client/v1/info?ext=21&device=LABgig", schluessel=KEY)
    check(not i["mobile_auth"], "Kennwort von LABgig abrufbar")


@scenario
def s24_lange_klingeln(lab):
    """Interne Anrufe klingeln 60 s, Kamailio darf nicht vorher abbrechen"""
    c, d = lab.phone("LABc"), lab.phone("LABd")
    dd = d.call("22")
    dc = c.wait_incoming()
    check(dc, "LABc klingelt nicht")
    check(not dc.wait_state("ended", 35), f"klingelt nur kurz, Status beim Anrufer {dd.status}")
    dc.answer()
    check(dd.wait_state("up"), "nach 35 s nicht mehr annehmbar")
    hoeren_sich(dd, dc)


@scenario
def s25_hinweis_am_tischtelefon(lab):
    """Gehalten: Tischtelefone der Nummer bekommen den Hinweis auf *8, nicht das haltende Gerät und nicht die Apps"""
    ruf("PUT", "/api/anlage/einstellungen", {"hinweis_ruf": False})
    try:
        nachricht_statt_anruf(lab)
    finally:
        ruf("PUT", "/api/anlage/einstellungen", {"hinweis_ruf": True})


def nachricht_statt_anruf(lab) -> None:
    app = lab.phone("LABb", app=";cme-srtp=1")
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for halter, anderer, anruf in ((a, b, lambda: connect(c, a)), (b, a, lambda: connect(b, c)[::-1])):
        dc, dh = anruf()
        for p in lab.phones:
            p.texte.clear()
        halten(dh)
        time.sleep(1)
        check(anderer.texte == [], "Hinweis zu früh")
        time.sleep(2.5)
        check(len(anderer.texte) == 1 and anderer.texte[0].endswith("wird gehalten. *8 zum Übernehmen"),
              f"{anderer.device}: {anderer.texte}")
        check(halter.texte == [] and app.texte == [] and c.texte == [],
              f"unerwartet: Halter {halter.texte}, App {app.texte}, Gegenseite {c.texte}")
        d = anderer.call("*8")
        check(d.wait_state("up"), f"*8: {d.status}")
        hoeren_sich(d, dc)
        d.hangup()
        time.sleep(0.5)


@scenario
def s27_hinweis_anruf(lab):
    """Gehalten: Tischtelefone klingeln kurz, Abheben übernimmt. Apps und das haltende Gerät klingeln nicht."""
    app = lab.phone("LABb", app=";cme-srtp=1")
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")

    def leeren():
        for p in lab.phones:
            while p.incoming.qsize():
                p.incoming.get()

    def still(*geraete):
        check(all(p.incoming.empty() for p in geraete), "es klingelt, wo es nicht soll")

    dc, dh = connect(c, a)
    leeren()
    halten(dh)
    check(not b.wait_incoming(1.5), "Hinweis zu früh")
    r = b.wait_incoming(4)
    check(r, "Tischtelefon klingelt nicht")
    von = r.invite.header("from")
    check("Gehalten: Küche" in von and "*8@" in von.replace("%2A", "*"), f"Anzeige: {von}")
    still(a, app, c)
    check(not r.wait_state("ended", 8), "klingelt zu kurz")
    check(r.wait_state("ended", 4), "klingelt zu lange")
    check("cause=200" in r.grund or "cause=26" in r.grund, f"gilt als verpasst: {r.grund!r}")

    # Fortsetzen beendet das Klingeln
    check(dh.resume() == 200, "Fortsetzen abgelehnt")
    halten(dh)
    r = b.wait_incoming(5)
    check(r and dh.resume() == 200 and r.wait_state("ended", 2), "klingelt nach dem Fortsetzen weiter")

    # Abheben übernimmt, in beide Richtungen hintereinander
    halten(dh)
    r = b.wait_incoming(5)
    check(r, "klingelt beim zweiten Halten nicht")
    r.answer()
    uebernommen(r, dh, dc)
    leeren()
    time.sleep(8)                                  # die Klingelzeit läuft ab, das Gespräch bleibt
    check(r.state == "up", "Gespräch endet mit der Klingelzeit")
    halten(r)
    r2 = a.wait_incoming(5)
    check(r2, "LABa klingelt nicht, nachdem LABb hält")
    check("Gehalten: Küche" in r2.invite.header("from"), f"Anzeige danach: {r2.invite.header('from')}")
    still(b, app)
    r2.answer()
    uebernommen(r2, r, dc)


@scenario
def s26_name_im_push(lab):
    """Der Anrufername kommt auch mit Umlauten im Push an"""
    lab.phone("LABa", app=f";cme-srtp=1;pn-provider=apns;pn-prid={'ab' * 32}:voip;pn-param=TEAM.app.voip")
    c = lab.phone("LABc")
    d = c.call("21")
    ende, von = time.time() + 15, None            # das Relay schreibt seinen Stand alle 5 s
    while not von and time.time() < ende:
        time.sleep(0.5)
        von = (ruf("GET", "/api/phoneapp")["relay"].get("last_push") or {}).get("from")
    d.hangup()
    check(von == "Küche", f"Name im Push: {von!r}")


@scenario
def s21_makeln(lab):
    """zweimal hin und her: keine Mitteilung, obwohl *8 jederzeit ginge"""
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    last = events(0, 0)["last"]
    da, _ = connect(a, c)
    halten(da)
    da2, _ = connect(a, d)
    for _ in range(2):
        halten(da2)
        check(da.resume() == 200, "Fortsetzen abgelehnt")
        time.sleep(1)
        halten(da)
        check(da2.resume() == 200, "Fortsetzen abgelehnt")
        time.sleep(1)
    r = events(last, 0)
    check(r["events"] == [], f"Mitteilung beim Makeln: {r['events']}")


@scenario
def s19_fremde_call_id(lab):
    """Wer die Call-ID eines fremden Gesprächs noch einmal benutzt, darf es sich damit nicht aneignen"""
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    da, _ = connect(a, c)
    halten(da)
    x = d.call("22", call_id=da.call_id)
    check(x.wait_state("ended", 5) and x.status == 403, f"fremde Call-ID: {x.state}, Status {x.status}")
    y = d.call("22", replaces(da, "rfc"))
    check(y.wait_state("ended", 5) and y.status == 403, f"danach übernommen: {y.state}, Status {y.status}")
    check(da.resume() == 200, "LABa kann nicht fortsetzen")


@scenario
def s20_nicht_erreichbar(lab):
    """allein an der eigenen Nummer, abgemeldeter Anschluss, unbekannte Nummer: kein Klingeln ins Leere"""
    c = lab.phone("LABc")
    for ziel in ("22", "23", "99"):
        x = c.call(ziel)
        check(x.wait_state("ended", 8), f"{ziel}: kein Ende ({x.state})")
        check(400 <= x.status < 700 and x.status != 408, f"{ziel}: Status {x.status}")
    check(not c.wait_incoming(0.1), "LABc klingelt selbst")


def anrufen(number: str, dauer: float = 600) -> None:
    lab = Lab()
    try:
        p = lab.phone("LABc")
        p.hz = 400
        d = p.call(number)
        print(f"22 ruft {number} an (60 s) …", flush=True)
        if not d.wait_state("up", 60):
            return print(f"nicht angenommen, Status {d.status}")
        print("angenommen, Ende mit Strg-C oder Auflegen", flush=True)
        ende = time.time() + dauer
        while d.state == "up":
            if time.time() > ende:
                d.hangup()
                return print("Anrufer legt auf")
            time.sleep(2)
            print("RTP kommt an" if d.packets_recent() else "kein RTP", flush=True)
        print("beendet")
    except KeyboardInterrupt:
        pass
    finally:
        lab.close()


def annehmen(dauer: float) -> None:
    """22 (400 Hz) und 23 (800 Hz) nehmen dauer Sekunden lang jeden Anruf an"""
    lab, gespraeche, start = Lab(), [], time.time()
    try:
        phones = [lab.phone("LABc"), lab.phone("LABd")]
        phones[0].hz, phones[1].hz = 400, 800
        print("22 und 23 nehmen an", flush=True)
        while time.time() < start + dauer:
            for p in phones:
                if d := p.wait_incoming(0.2):
                    d.answer()
                    gespraeche.append([d, None])
            for g in gespraeche:
                zustand = (g[0].state, "RTP" if g[0].packets_recent() else "kein RTP")
                if zustand != g[1]:
                    g[1] = zustand
                    print(time.strftime("%T", time.gmtime()), g[0].phone.number, *zustand, flush=True)
    finally:
        lab.close()


def bereit() -> None:
    """Kamailio übernimmt neue Geräte binnen 20 s"""
    lab = Lab()
    try:
        for versuch in range(45):
            try:
                for name in DEVICES:
                    lab.phone(name)
                return
            except Fehler:
                if versuch == 44:
                    raise
                time.sleep(1)
    finally:
        lab.close()


def main(args: list[str]) -> int:
    global KEY
    KEY, geraete = einrichten()
    DEVICES.update(geraete)
    bereit()
    if args[:1] == ["--anrufen"]:
        anrufen(args[1], *map(float, args[2:3]))
        return 0
    if args[:1] == ["--annehmen"]:
        annehmen(float(args[1]))
        return 0
    failed = 0
    for name in args or SCENARIOS:
        lab, f = Lab(), SCENARIOS[name]
        try:
            print(f"{name} {f(lab) or 'ok'}", flush=True)
        except Fehler as e:
            failed += 1
            print(f"{name} FEHLER {e}", flush=True)
        finally:
            lab.close()
            time.sleep(0.5)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
