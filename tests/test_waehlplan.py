"""Wählplan für Asterisk aus den Daten von cme-web (waehlplan.py)"""
import os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from waehlplan import Daten, e164, extensions, mailboxes, pjsip


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def daten(namen=("Thomas", "Küche")):
    return Daten(standorte=[{"id": 1, "name": "Zentrale", "vorwahl": "6187", "notruf_leitung": None}],
                 anschluesse=[{"nummer": "21", "name": namen[0], "standort": 1, "abgehend": None},
                              {"nummer": "22", "name": namen[1], "standort": 1, "abgehend": None}],
                 gruppen=[{"nummer": "30", "name": "Alle", "mitglieder": ["21", "22"], "sekunden": 25}],
                 rufnummern=[], leitungen=[])


def kontexte(text):
    out, name = {}, ""
    for z in text.splitlines():
        if m := re.match(r"\[([\w-]+)\]$", z):
            name = m.group(1)
            assert name not in out, "Kontext doppelt"
            out[name] = []
        elif z and not z.startswith(";"):
            out[name].append(z)
    return out


k = kontexte(extensions(daten()))
nummern = [m.group(1) for z in k["von-geraet"] if (m := re.match(r"exten => ([^,]+),1,", z))]
check(sorted(nummern) == sorted(["21", "22", "30", "*8", "uebernehmen", "110", "112", "*98", "_*98X!", "_+X.", "_0X.", "_[1-9]XXXX!", "_11X"]), f"je Nummer ein Eintrag: {nummern}")
t = "\n".join(k["von-geraet"])
check("Dial(PJSIP/21@kamailio,60," in t, "Anschluss klingelt an allen Geräten über Kamailio")
check("Dial(PJSIP/21@kamailio&PJSIP/22@kamailio,25," in t, "Gruppe klingelt gemeinsam, eigene Dauer")
for z in k["von-geraet"]:
    if re.match(r"exten => (21|22|30),1,", z):
        check(z.endswith("Gosub(anrufer,s,1)"), "zuerst wird der Anrufer geprüft: " + z)
a = k["anschluss"]
check("exten => _X!,1,Hangup(21)" in a, "unbekannter Anrufer wird abgelehnt")
check(any("CALLERID(name)=Küche" in z for z in a), "Anzeigename aus dem Anschluss")

# Namen können keine Zeilen und keine Ausdrücke einschleusen
gut = extensions(daten())
for boese in ("A\nexten => 99,1,System(x)", "A\r\n[neu]", "A;B", "A,B)", "A${SHELL(x)}", "A$[1+1]", 'A"B', "A\\", "#include x"):
    x = extensions(daten((boese, "Küche")))
    check(len(x.splitlines()) == len(gut.splitlines()), f"keine zusätzliche Zeile: {boese!r}")
    z = next(z for z in x.splitlines() if "CALLERID(name)=" in z)
    wert = z.split("CALLERID(name)=", 1)[1]
    check(wert.endswith(")") and not re.search(r"[$;,\[\]{}()\"\\#]", wert[:-1]), f"nur Text: {wert}")

check(kontexte(extensions(Daten([], [], [], [], []))).keys() >= {"von-geraet", "anschluss"}, "leere Anlage: Kontexte da")

# --- Postfächer ---
def mit(*postfaecher, namen=("Thomas", "Küche")):
    d = daten(namen)
    return Daten(d.standorte, d.anschluesse, d.gruppen, [], [], [{"eingeschaltet": 1, "sekunden": 25, "email": "", **p} for p in postfaecher])


zeilen = lambda d: [z for z in mailboxes(d).splitlines() if not z.startswith(";")]
check(zeilen(daten()) == [], "ohne Postfach keine Zeile")
check(zeilen(mit({"nummer": "21", "pin": "0471", "email": "a@example.org"}, namen=('Müller, Büro; "Süd"|x', "Küche")))
      == ["21 => 0471,Müller Büro Süd x,a@example.org,,attach=yes|delete=no"], "Zeile mit E-Mail, Name ohne Trennzeichen")
check(zeilen(mit({"nummer": "30", "pin": "12345"})) == ["30 => 12345,Alle,"], "Gruppe ohne E-Mail")
check(zeilen(mit({"nummer": "21", "pin": "0471", "eingeschaltet": 0})) == [], "abgeschaltet: keine Zeile")


def schritte(d, nr):
    z = kontexte(extensions(d))["von-geraet"]
    i = z.index(f"exten => {nr},1,Gosub(anrufer,s,1)")
    return [x for x in z[i + 1:next((j for j in range(i + 1, len(z)) if z[j].startswith("exten")), len(z))]]


d = mit({"nummer": "21", "pin": "0471"}, {"nummer": "22", "pin": "0471", "eingeschaltet": 0}, {"nummer": "30", "pin": "1", "sekunden": 99})
check("Dial(PJSIP/21@kamailio,25," in schritte(d, "21")[0]
      and schritte(d, "21")[1:] == [" same => n,Set(POSTFACH=21)", " same => n,Goto(aufsprechen,s,1)"], "Anschluss: nach 25 s ins Postfach")
check("Dial(PJSIP/22@kamailio,60," in schritte(d, "22")[0] and schritte(d, "22")[1:] == [" same => n,Hangup()"], "ohne Postfach wie bisher")
check("Dial(PJSIP/21@kamailio&PJSIP/22@kamailio,25," in schritte(d, "30")[0]
      and schritte(d, "30")[1:] == [" same => n,Set(POSTFACH=30)", " same => n,Goto(aufsprechen,s,1)"], "Gruppe: eigene Klingelzeit, eigenes Postfach")
check(kontexte(extensions(d))["postfach"] == ["exten => 21,1,Return()", "exten => 30,1,Return()"], "eingeschaltete Postfächer")
check(kontexte(extensions(daten()))["postfach"] == [], "keine Postfächer")

# --- Rufnummern ---
for gewaehlt, vorwahl, erwartet in (
        ("+4930123", "6187", "+4930123"), ("004930123", "6187", "+4930123"), ("030123", "6187", "+4930123"),
        ("98765", "6187", "+49618798765"), ("0033123", "6187", "+33123"), ("98765", "", ""), ("+490123456", "6187", ""),
        ("+0123456", "", ""), ("", "6187", ""), ("12a", "6187", "")):
    check(e164(gewaehlt, vorwahl) == erwartet, f"e164({gewaehlt!r}, {vorwahl!r}) = {e164(gewaehlt, vorwahl)!r}")

# --- Leitungen im Wählplan ---
def anlage(notruf=None):
    d = daten()
    d.standorte[0]["notruf_leitung"] = notruf
    d.standorte.append({"id": 2, "name": "Lager", "vorwahl": "", "notruf_leitung": None})
    d.anschluesse[0]["abgehend"] = "+4961871111"
    l = dict(format="e164", gerufen="to", ausland=0, minuten=120, gleichzeitig=2)
    d.leitungen.extend([{**l, "id": 1, "standort": 2}, {**l, "id": 2, "standort": 1, "format": "national", "gerufen": "fest"},
                        {**l, "id": 3, "standort": 1, "format": "ohneplus", "gerufen": "ruri", "ausland": 1}])
    d.rufnummern.extend([{"e164": "+4961871111", "leitung": 1, "ziel": "21"}, {"e164": "+4961872222", "leitung": 2, "ziel": "30"}])
    return kontexte(extensions(d))


k = anlage()
check("exten => 112,1,Goto(notruf,112,1)" in k["von-geraet"] and "exten => 110,1,Goto(notruf,110,1)" in k["von-geraet"],
      "110 und 112 sind feste Einträge")
def abgehend(k, nr):
    i = k["abgehend"].index(next(z for z in k["abgehend"] if z.startswith(f"exten => {nr},1,")))
    return k["abgehend"][i:i + 5]
check(any("ABGEHEND=+4961871111" in z for z in abgehend(k, "21")) and any("LEITUNG=1" in z for z in abgehend(k, "21")), "21 ruft über Leitung 1 an")
check(not any("ABGEHEND" in z for z in abgehend(k, "22")[:4]), "22 hat keine abgehende Nummer")
reihe = lambda k, nr: next(z for z in abgehend(k, nr) if "NOTRUF=" in z).split("NOTRUF=")[1].rstrip(")")
check((reihe(k, "21"), reihe(k, "22")) == ("1-2-3-", "2-3-1-"), f"Notruf ohne Notrufleitung: eigene, Standort, übrige {reihe(k, '21')} {reihe(k, '22')}")
k = anlage(3)
check((reihe(k, "21"), reihe(k, "22")) == ("3-1-2-", "3-2-1-"), "Notrufleitung des Standorts zuerst")
check({"von-leitung-1", "von-leitung-2", "von-leitung-3"} <= k.keys(), "je Leitung ein Kontext für Anrufe von draußen")
check("exten => +4961871111,1,Goto(von-geraet,21,klingeln)" in k["eigene"] and "exten => +4961872222,1,Goto(von-geraet,30,klingeln)" in k["eigene"],
      "eigene Nummern klingeln intern, ohne den Anrufer als Gerät zu prüfen")
check(any("GERUFEN=+4961872222" in z for z in k["von-leitung-2"]), "fest: die einzige Nummer der Leitung")
fest = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../asterisk/etc-anlage/extensions.conf")).read()
n = fest.split("[notruf]")[1].split("\n[")[0]
check(not any(w in n for w in ("L_MINUTEN", "GROUP", "L_AUSLAND", "REST", "amt-kanal")), "Notruf ohne Prüfung von Minuten, Anzahl und Ausland")

# --- Leitungen (pjsip_anlage.conf) ---
def leitung(id, **w):
    return {"id": id, "name": f"L{id}", "art": "provider", "standort": 1, "host": f"sip{id}.example.net", "port": 5060,
            "transport": "udp", "benutzer": f"konto{id}", "kennwort": "geheim", "anmelden": 1, "format": "e164",
            "gerufen": "to", "absender": "pai", "ausland": 0, "minuten": 120, "gleichzeitig": 2, **w}


def abschnitte(text):
    """{(Name, type): {Schlüssel: Wert}}, gelesen wie Asterisk: ; beginnt einen Kommentar, \\; nicht"""
    out, name, d = {}, "", {}
    for z in text.splitlines():
        z = re.sub(r"(?<!\\);.*", "", z).replace("\\;", ";").strip()
        if m := re.match(r"\[([\w-]+)\]$", z):
            name, d = m.group(1), {}
        elif z:
            k, v = z.split("=", 1)
            d[k.strip()] = v.strip()
            if k.strip() == "type":
                assert (name, d["type"]) not in out, "Abschnitt doppelt"
                out[(name, d["type"])] = d
    return out


def mit(*leitungen):
    return abschnitte(pjsip(Daten([], [], [], [], list(leitungen)), "192.168.1.110"))


x = mit(leitung(1), leitung(2, art="fritzbox", transport="tcp", absender="konto", gerufen="fest"),
        leitung(3, art="sip", transport="tls", port=5061, absender="from"),
        leitung(4, art="trunk", anmelden=0, benutzer="", kennwort=None, host="10.0.0.5", gerufen="ruri", absender="from"))
check({n for n, t in x if t == "registration"} == {"leitung-1", "leitung-2", "leitung-3"}, "Anmeldung nur, wo verlangt")
for i in (1, 2, 3):
    r = x[(f"leitung-{i}", "registration")]
    check(r["line"] == "yes" and r["endpoint"] == r["outbound_auth"] == f"leitung-{i}", f"Anmeldung {i} gehört zu ihrer Leitung")
    check(int(r["fatal_retry_interval"]) == int(r["forbidden_retry_interval"]) == 300 and r["auth_rejection_permanent"] == "yes" and int(r["max_retries"]) > 1000, "gibt nach Ablehnung nicht auf")
    check(r["max_random_initial_delay"] == "1", "meldet sich nach Start und Änderung sofort an")
for i in range(1, 5):
    e = x[(f"leitung-{i}", "endpoint")]
    check(e["context"] == f"von-leitung-{i}" and e["trust_id_inbound"] == "yes" and e["direct_media"] == "no" and e["send_connected_line"] == "no"
          and e["allow_transfer"] == "no", f"Endpunkt {i}")
check([x[(f"leitung-{i}", "endpoint")].get("media_encryption") for i in range(1, 5)] == [None, None, "sdes", None], "SRTP nur mit TLS")
check([x[(f"leitung-{i}", "endpoint")]["transport"] for i in range(1, 5)]
      == ["transport-udp", "transport-tcp", "transport-tls", "transport-udp"], "Transport")
for t in ("transport-tcp", "transport-tls"):
    check(x[(t, "transport")]["external_media_address"] == x[(t, "transport")]["external_signaling_address"] == "192.168.1.110", t)
check(x[("transport-tls", "transport")]["verify_server"] == "yes", "TLS prüft das Zertifikat")
check(not any(t == "transport" for _, t in mit(leitung(1))), "ohne TCP und TLS kein weiterer Transport")
check(x[("leitung-3", "aor")]["contact"] == "sip:sip3.example.net:5061;transport=tls", "Contact mit Transport")
check(x[("leitung-1", "registration")]["client_uri"] == "sip:konto1@sip1.example.net", "Anmeldename")
e = [x[(f"leitung-{i}", "endpoint")] for i in range(1, 5)]
check((e[0]["from_user"], e[0]["send_pai"]) == ("konto1", "yes"), "Absender pai: Konto im From, Nummer im PAI")
check(e[1]["from_user"] == "konto2" and "send_pai" not in e[1], "Absender konto")
check("from_user" not in e[2] and "send_pai" not in e[2], "Absender from: Nummer im From")
check(("leitung-4", "auth") not in x and "outbound_auth" not in e[3], "feste IP ohne Kennwort")
check("qualify_frequency" in x[("leitung-4", "aor")] and "qualify_frequency" not in x[("leitung-1", "aor")],
      "nur ohne Anmeldung fragt Asterisk nach, ob die Gegenstelle da ist")
check(x[("leitung-4", "identify")]["match"] == "10.0.0.5" and x[("leitung-4", "identify")]["endpoint"] == "leitung-4", "an der Adresse erkannt")
for pw in ("a;b", ";--x", ">abc", "a\\", "#x", "a=b", "${X}", "ab\\;c", "[x]", "Käse"):
    t = pjsip(Daten([], [], [], [], [leitung(1, kennwort=pw)]), "192.168.1.110")
    check(f"password = {pw.replace(';', chr(92) + ';')}\n" in t, f"Kennwort maskiert: {pw!r}")
check(mit(leitung(1, benutzer="a@b;c"))[("leitung-1", "registration")]["client_uri"] == "sip:a%40b%3Bc@sip1.example.net", "Benutzer in der Adresse kodiert")
gut = len(pjsip(Daten([], [], [], [], [leitung(1)]), "192.168.1.110").splitlines())
check(len(pjsip(Daten([], [], [], [], [leitung(1, name="A\n[neu]")]), "192.168.1.110").splitlines()) == gut, "Name schleust keine Zeile ein")
print("ok")
