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

    # SIP-Adressen von außen sind abgeschaltet: die erste Anweisung ist die Ablehnung
    for n in ("FROM_EXT", "FROM_EXT_CONF", "TO_EXT_OUT", "CME_TO_EXT") if "WITH_EXT" in gesetzt else ():
        assert r[f"route[{n}]"][0].startswith('sl_send_reply("403"'), n
        assert r[f"route[{n}]"][1] == "exit;", n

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

# entrypoint.sh schaltet um
sh = (ROOT / "kamailio/entrypoint.sh").read_text()
assert "#!define WITH_ASTERISK" in sh
print("ok")
