"""Kamailio-Vorlage: Betrieb mit der CME unverändert, Betrieb ohne CME mit den nötigen Sperren."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEU = (ROOT / "kamailio/kamailio.cfg.template").read_text()
VORHER = (ROOT / "tests/daten/kamailio-vorher.cfg").read_text()


def auswerten(text: str, gesetzt: set) -> list:
    """#!ifdef/#!ifndef/#!else/#!endif wie Kamailio auswerten; Ergebnis ohne Kommentare und Leerzeilen"""
    out, stapel = [], []
    for zeile in text.splitlines():
        z = zeile.strip()
        if m := re.match(r"#!(ifdef|ifndef)\s+(\w+)", z):
            stapel.append((m.group(2) in gesetzt) == (m.group(1) == "ifdef"))
        elif z.startswith("#!else"):
            stapel[-1] = not stapel[-1]
        elif z.startswith("#!endif"):
            stapel.pop()
        elif all(stapel) and z and not z.startswith("#"):
            out.append(re.sub(r"\s+# .*", "", z))
    assert not stapel, "#!endif fehlt"
    return out


def routen(zeilen: list) -> dict:
    out, name = {}, ""
    for z in zeilen:
        if m := re.match(r"(\w*route(?:\[[\w:]+\])?) \{", z):
            name = m.group(1)
            out[name] = []
        elif name:
            out[name].append(z)
    return out


# --- Betrieb mit der CME: genau die Vorlage wie vorher ---
for gesetzt in (set(), {"WITH_EXT"}):
    assert auswerten(NEU, gesetzt) == auswerten(VORHER, gesetzt), f"CME-Betrieb geändert: {gesetzt}"

# --- Betrieb ohne CME ---
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    app, dlg, cme = (r[f"route[{n}]"] for n in ("FROM_APP", "WITHINDLG", "FROM_CME"))

    assert '"own=>' in text and '"adr=>' in text
    assert 'change_reply_status("100"' not in text, "180 wird unterdrückt (S14)"
    assert "Remote-Party-ID: <sip:$fU@" not in text and "Remote-Party-ID: <sip:$tU@" not in text

    # Identität der Geräte: nie übernehmen, auch nicht in Folgeanfragen (S13)
    weg = r["route[GERAET_HDR]"]
    for h in ("P-Asserted-Identity", "P-Preferred-Identity", "Remote-Party-ID", "Diversion", "X-CME-Geraet"):
        assert f'remove_hf("{h}");' in weg, h
    assert "route(GERAET_HDR);" in app and "route(GERAET_HDR);" in dlg
    for name, inhalt in r.items():
        for i, z in enumerate(inhalt):
            if z.startswith('append_hf("X-CME-Geraet'):
                davor = inhalt[:i]
                assert 'remove_hf("X-CME-Geraet");' in davor or "route(GERAET_HDR);" in davor, name

    # Übernehmen nur bei eigener Nummer (S6): vor dem Weiterleiten geprüft
    assert app.index("route(NUR_EIGENE);") < app.index("route(RELAY);")
    assert "route(REFER_PRUEFEN);" in dlg
    assert "$sht(own=>$ci) = $fU;" in app and "$sht(own=>$ci) = $rU;" in cme

    # Knopf „Voicemail“ (302): für alle Geräte, auch geweckte, die noch nicht angemeldet sind
    antwort = "\n".join(r["onreply_route[TO_APP]"])
    assert 'change_reply_status("603", "Decline");' in antwort
    assert antwort.count("route(PUSH_CANCEL);") == 2

    # Push (B4): cme-enc der App geht an den Relay, nur im Weckruf, nicht im Abbruch-Push
    assert 'if ($(var(addr){uri.param,cme-enc}) == "1") { $var(url) = $var(url) + "&enc=1"; }' in r["route[PUSH]"]
    assert not any('"&enc=" +' in z for z in r["route[PUSH]"])     # nie der rohe Wert der App
    assert not any("&enc=" in z for z in r["route[PUSH_CANCEL]"])

    # Konferenzen von draußen und Rückruf über das *9-Kürzel gibt es ohne CME nicht: zuerst die Ablehnung
    for n in ("FROM_EXT_CONF", "CME_TO_EXT") if "WITH_EXT" in gesetzt else ():
        assert r[f"route[{n}]"][0].startswith('sl_send_reply("403"'), n
        assert r[f"route[{n}]"][1] == "exit;", n

    # GERAET_HDR entfernt auch die Kopfzeilen für Adressen (nur Kamailio setzt sie, Review-Fokus 1)
    for h in ("X-CME-Ziel", "X-CME-Adresse"):
        assert f'remove_hf("{h}");' in weg, h
    # Asterisk -> Gerät: Adresse des Anrufers draußen als From für die Apps, Kopfzeile nicht weitergeben
    assert 'remove_hf("X-CME-Adresse");' in cme
    i = cme.index('remove_hf("X-CME-Adresse");')
    assert any(z.startswith("uac_replace_from(") for z in cme[i:]), "From aus X-CME-Adresse"
    # das Gerät setzt X-CME-Geraet erst nach der Entscheidung „nach draußen“: geht nie hinaus
    assert app.index('append_hf("X-CME-Geraet: $var(geraet)\\r\\n");') > max(
        j for j, z in enumerate(app) if "route(TO_EXT_OUT);" in z) if "WITH_EXT" in gesetzt else True

    # SIP-Adressen von draußen und nach draußen (WITH_EXT): über Asterisk bzw. direkt hinaus
    if "WITH_EXT" in gesetzt:
        aus = r["route[FROM_OUTSIDE]"]
        ext = r["route[FROM_EXT]"]
        out = r["route[TO_EXT_OUT]"]
        for inhalt, n in ((ext, "FROM_EXT"), (out, "TO_EXT_OUT")):
            assert not inhalt[0].startswith('sl_send_reply("403"'), n
            assert not any("Adressen von draussen sind abgeschaltet" in z for z in inhalt), n
        # FROM_OUTSIDE: Kopfzeilen des Anrufers weg, bevor es zu Asterisk geht
        g = aus.index("route(GERAET_HDR);")
        assert g < aus.index("route(FROM_EXT);")
        assert g > max(j for j, z in enumerate(aus) if z == "route(DOMAIN_PRUEFEN);"), "erst die Domain"
        # FROM_EXT: feste Extension adresse bei Asterisk, Ziel und Adresse in Kopfzeilen
        text_ext = "\n".join(ext)
        assert '$ru = "sip:adresse@${CME_IP}:${CME_PORT}";' in ext
        assert any(z.startswith('append_hf("X-CME-Ziel: ') for z in ext)
        assert any(z.startswith('append_hf("X-CME-Adresse: ') for z in ext)
        assert '$du = "sip:${CME_IP}:${CME_PORT};transport=udp";' in ext
        assert 't_on_failure("FROM_APP");' in ext and "route(RELAY);" in ext
        assert "direction=ext direction=int" in text_ext
        assert "remove_hf(\"Replaces\");" in ext and "record_route();" in ext
        # Ziel nur Ziffern, Adresse nur aus harmlosen Zeichen (wird zum From für die Apps)
        assert '$var(num) =~ "^[0-9]+$"' in text_ext
        # kein *9-Kürzel und kein XN: ohne CME
        for n in ("FROM_EXT", "FROM_CME", "FROM_APP"):
            assert not any("XN:" in z or '"*9"' in z or "\\*9" in z or "*9" in z for z in r[f"route[{n}]"]), n
        # nach draußen: interne Kopfzeilen weg, sonst wie mit CME (Domain-Prüfung, Absender, TLS)
        for h in ("X-CME-Geraet", "X-CME-Ziel", "X-CME-Adresse", "Diversion"):
            assert f'remove_hf("{h}");' in out, h
        assert out.index("route(DOMAIN_PRUEFEN);") < out.index("route(EXT_OUT_ID);") < out.index("route(RELAY);")
        # Anrufer draußen (Adresse) darf nicht verbinden (REFER): Asterisk wählte sonst für das Gerät neu
        assert any("is_method(\"REFER\") && $var(extsock)" in z for z in dlg)
        # … auch nicht die Gegenstelle eines Anrufs NACH draußen (ext 3, Absender nicht die App in xo): sonst wählte
        # ein Tischtelefon, das Blind Transfer befolgt, mit eigenen Rechten (Leitungen, 110). Vor REFER_PRUEFEN.
        sperre = [z + " " + dlg[i + 1] for i, z in enumerate(dlg) if z.startswith('if (is_method("REFER") && $var(extsock)')]
        assert len(sperre) == 1, sperre
        assert "$sht(ext=>$ci) != 3)" not in sperre[0], sperre[0]
        assert "$si != $sht(xo=>$ci)" in sperre[0], sperre[0]
        assert min(i for i, z in enumerate(dlg) if z.startswith('if (is_method("REFER") && $var(extsock)')) < dlg.index(
            "route(REFER_PRUEFEN);")
        # Adressanruf von draußen klingelt so lange wie intern (Asterisk bestimmt die Klingeldauer), nicht 30 s
        assert "t_set_fr(125000, 5000);" in ext and ext.index("t_set_fr(125000, 5000);") < ext.index("route(RELAY);")
        # eigene Domain mit Punkt am Ende (anna@anlage.test.) geht nicht hinaus: 404 vor der Domain-Regel
        assert 'sl_send_reply("404", "Nicht gefunden");' in out
        assert out.index('sl_send_reply("404", "Nicht gefunden");') < out.index("route(DOMAIN_PRUEFEN);")

# --- Domain-Regeln (alle Betriebsarten mit Zugang von außen) ---
for gesetzt in ({"WITH_EXT"}, {"WITH_ASTERISK", "WITH_EXT"}, set(), {"WITH_ASTERISK"}):
    zeilen = auswerten(NEU, gesetzt | {"WITH_EXT"})
    r = routen(zeilen)
    pr = r["route[DOMAIN_PRUEFEN]"]
    assert "route(F2B);" not in pr
    text = "\n".join(pr)
    assert '$var(dok) = 1;' in text and '$sht(alias=>@m) == $null' in text
    assert "{s.tolower}" in text and "{re.subst,/\\.$//}" in text, "Eingabe normalisieren"
    assert '"${PUBLIC_DOMAIN}"' in text and '"${EXT_NAME}"' in text and '"@d="' in text, "eigene Domains"
    assert '"@x="' in text and '"@x=*."' in text and text.count("while (") == 1

    def pruefe(route, vor, domain):
        inhalt = r[f"route[{route}]"]
        aufrufe = [i for i, z in enumerate(inhalt) if z == "route(DOMAIN_PRUEFEN);"]
        assert aufrufe, route
        for i in aufrufe:
            assert inhalt[i - 1] == f"$var(pdom) = {domain};", (route, inhalt[i - 1])
            assert inhalt[i + 1] == "if ($var(dok) == 0) {", route
            block = inhalt[i + 1:inhalt.index("}", i + 1)]
            assert 'sl_send_reply("403", "Domain nicht erlaubt");' in block and "exit;" in block, route
            assert "route(F2B);" not in block, route
            assert not any("$fU" in z or "$rU" in z or "$fu" in z or "$ru" in z for z in block), "nur die Domain"
        for v in vor:
            for j, z in enumerate(inhalt):
                if z == v:
                    assert any(i < j for i in aufrufe), (route, v)
        return aufrufe

    pruefe("FROM_OUTSIDE", ("route(FROM_EXT);", "route(FROM_EXT_CONF);"), "$fd")
    pruefe("TO_EXT_OUT", ("route(EXT_OUT_ID);",), "$rd")
    if "WITH_ASTERISK" not in gesetzt:
        cte = r["route[CME_TO_EXT]"]
        a = pruefe("CME_TO_EXT", ("route(EXT_OUT_ID);", "route(RELAY);", "record_route();"),
                   "$(var(to){s.select,1,@})")
        assert cte.index("$var(to) = $sht(xn=>$var(tk));") < a[0]

# --- Besetztanzeige: Gespräche der Apps an Adressen melden (nur mit WITH_EXT, alle Betriebsarten) ---
for gesetzt in ({"WITH_EXT"}, {"WITH_ASTERISK", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    r = routen(zeilen)
    gm = r["route[GESPRAECH_MELDEN]"]
    text = "\n".join(gm)
    assert '$uac_req(method) = "NOTIFY";' in gm and "uac_req_send();" in gm
    assert '$uac_req(ruri) = "sip:cme-web@${HOST_IP}:${SHARED_LINE_PORT}";' in gm
    hdrs = " ".join(gm[[i for i, z in enumerate(gm) if z.startswith("$uac_req(hdrs)")][0]:])
    for h in ("Event: x-cme-gespraech", "X-CME-Number: ", "X-CME-Call: ", "X-CME-Zustand: "):
        assert h in hdrs, h
    assert hdrs.count("\\r\\n") == 4, "genau vier Kopfzeilen"
    # Beginn: nur beim 200 OK auf das INVITE, einmal je Call-ID
    rep = r["onreply_route[MANAGE]"]
    i = rep.index('if ($rs == 200 && $rm == "INVITE" && $sht(xnr=>$ci) != $null && $sht(xnr=>b$ci) == $null) {')
    assert rep[i + 1:i + 5] == ['$sht(xnr=>b$ci) = 1;', '$var(gnr) = $sht(xnr=>$ci);', '$var(gzu) = "beginn";',
                                "route(GESPRAECH_MELDEN);"]
    # Ende: beim BYE, nur nach gemeldetem Beginn, danach beide Einträge weg
    dlg = r["route[WITHINDLG]"]
    j = dlg.index('if ($sht(xnr=>b$ci) != $null) {')
    assert dlg[j + 1:j + 4] == ['$var(gnr) = $sht(xnr=>$ci);', '$var(gzu) = "ende";', "route(GESPRAECH_MELDEN);"]
    assert dlg.index('sht_rm("xnr", "$ci");') > j and dlg.index('sht_rm("xnr", "b$ci");') > j
    assert dlg.index('if (is_method("BYE")) {') < j
    # Nummer der App wird nur bei Anrufen nach draußen gemerkt (nicht beim Rückruf eines Tischtelefons)
    assert "$sht(xnr=>$ci) = $fU;" in r["route[TO_EXT_OUT]"] and "$sht(xnr=>$ci) = $fU;" not in "\n".join(
        r.get("route[CME_TO_EXT]", []))
    assert text.count("route(") == 0
# ohne WITH_EXT nichts davon
for gesetzt in (set(), {"WITH_ASTERISK"}):
    zeilen = auswerten(NEU, gesetzt)
    assert "route[GESPRAECH_MELDEN]" not in routen(zeilen)
    assert not any("GESPRAECH_MELDEN" in z or "xnr" in z for z in zeilen)

# entrypoint.sh schaltet um
sh = (ROOT / "kamailio/entrypoint.sh").read_text()
assert "#!define WITH_ASTERISK" in sh
# Domains als Makros klein (M3), SIP_DOMAIN (Realm) wie gesetzt; Kleinbuchstaben ergeben dieselbe Datei wie vorher
assert '${PUBLIC_DOMAIN_K:-invalid}' in sh and '${EXT_NAME_K:-invalid}' in sh and '"s|\\${SIP_DOMAIN}|${SIP_DOMAIN}|g"' in sh
import subprocess
klein = subprocess.run(["sh", "-c", 'printf %s "$1" | tr "A-Z" "a-z"', "-", "Sip-GW.Example.DE"], capture_output=True, text=True)
assert klein.stdout == "sip-gw.example.de", klein.stdout
print("ok")
