"""Leitungen vor der CME (trunk.py): Prüfen, Nummern umwandeln, Dateien für Kamailio.
Start: tests/run.sh test_trunk"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import trunk as T
from geheim import Geheim


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, text):
    try:
        f()
    except T.TrunkFehler as e:
        check(text in str(e), f"Fehler: {e}")
        return
    raise SystemExit(f"kein Fehler, erwartet: {text}")


GEHEIM = Geheim(Path(tempfile.mkdtemp()) / "anlage.key")


def leitung(**k):
    d = {"id": 1, "name": "Giganetz", "aktiv": True, "server": "sip.giganetz.de", "port": 5060, "transport": "udp",
         "anmeldung": True, "benutzer": "konto1", "authname": "", "kennwort": "geh:eim \\x", "realm": "",
         "vorwahl": "6187", "nummern": ["+496187999"], "format": "plus", "gerufen": "fest",
         "absender": ["from", "pai", "ppi"]}
    d.update(k)
    return d


def doc(*ls, **k):
    d = {"leitungen": list(ls), "standard": ls[0]["id"] if ls else None, "ablehnen": False}
    d.update(k)
    return d


def test_normal():
    check(T.normal("+496187999", "6187") == "+496187999", "+ bleibt")
    check(T.normal("00496187999", "6187") == "+496187999", "00")
    check(T.normal("06187999", "6187") == "+496187999", "national")
    check(T.normal("999", "6187") == "+496187999", "Ortsnummer")
    check(T.normal("004315551", "6187") == "+4315551", "Ausland")
    check(T.normal("anonymous", "6187") == "anonymous", "anonymous bleibt")


def test_zum_anbieter():
    check(T.zum_anbieter("+496187999", "plus") == "+496187999", "plus")
    check(T.zum_anbieter("+496187999", "ohneplus") == "496187999", "ohneplus")
    check(T.zum_anbieter("+496187999", "nullnull") == "00496187999", "nullnull")
    check(T.zum_anbieter("+496187999", "national") == "06187999", "national")
    check(T.zum_anbieter("+4315551", "national") == "004315551", "national Ausland")
    check(T.zum_anbieter("110", "plus") == "110", "Notruf unverändert")


def test_pruefen():
    fehler(lambda: T.pruefen(doc(leitung(transport="tls")), geheim=GEHEIM), "Transport")
    fehler(lambda: T.pruefen(doc(leitung(vorwahl="06187")), geheim=GEHEIM), "Ortsvorwahl")
    fehler(lambda: T.pruefen(doc(leitung(nummern=["06187999"])), geheim=GEHEIM), "+49")
    fehler(lambda: T.pruefen(doc(leitung(), leitung(id=2, name="Easybell")), geheim=GEHEIM),
           "Nummer +496187999 gehört schon zu Giganetz")
    fehler(lambda: T.pruefen(doc(leitung(), standard=7), geheim=GEHEIM), "Standardleitung")
    fehler(lambda: T.pruefen(doc(leitung(anmeldung=True, kennwort="")), geheim=GEHEIM), "Kennwort")
    d = T.pruefen(doc(leitung()), geheim=GEHEIM)
    check(d["leitungen"][0]["kennwort"] != "geh:eim \\x", "Kennwort verschlüsselt")
    check(GEHEIM.auf(d["leitungen"][0]["kennwort"].encode()) == "geh:eim \\x", "Kennwort entschlüsselbar")
    d2 = T.pruefen(doc(leitung(kennwort="")), alt=d, geheim=GEHEIM)
    check(d2["leitungen"][0]["kennwort"] == d["leitungen"][0]["kennwort"], "leeres Kennwort behält das alte")
    fehler(lambda: T.pruefen(doc(leitung(nummern=["+496187999X"])), geheim=GEHEIM), "einzelne Nummer")
    d3 = T.pruefen(doc(leitung(nummern=["+496187999X", "+496187998"], gerufen="ruri")), geheim=GEHEIM)
    check(d3["leitungen"][0]["nummern"] == ["+496187999X", "+496187998"], "Block mit X")


def test_leitung_fuer():
    d = doc(leitung(nummern=["+496187999X"]), leitung(id=2, name="Easybell", nummern=["+4961879991X", "+496187999"]))
    check(T.leitung_fuer("+496187999", d) == 2, "Nummer vor Block")
    check(T.leitung_fuer("+4961879995", d) == 1, "Block")
    check(T.leitung_fuer("+49618799912", d) == 2, "längster Block")
    check(T.leitung_fuer("+4930123", d) is None, "unbekannt")


def test_kamailio_trunk():
    d = T.pruefen(doc(leitung(), leitung(id=2, name="Easybell", server="sip.easybell.de", anmeldung=False,
                                         kennwort="", nummern=["+4961879990X"], gerufen="ruri", format="ohneplus"),
                      leitung(id=3, name="Aus", aktiv=False, nummern=["+4930123"])), geheim=GEHEIM)
    t = T.kamailio_trunk(d, {2: ["217.10.68.150", "212.9.44.242"]}, "203.0.113.5")
    zeilen = t.splitlines()
    check("L1 sip.giganetz.de 5060 udp plus 6187 fest from,pai,ppi +496187999 +496187999" in zeilen, "Leitung 1")
    check("A217.10.68.150 2" in zeilen and "A212.9.44.242 2" in zeilen, "Adressen")
    check("N+496187999 1" in zeilen and "B+4961879990 2" in zeilen, "Nummer und Block")
    check("Kkonto1 1" in zeilen and "Ktk1 1" in zeilen, "Kontakt-Benutzer und l_uuid")
    check("U1 konto1 -" in zeilen, "Digest-Name")
    check("S 1" in zeilen and "P 203.0.113.5" in zeilen and "R 1" not in zeilen, "Standard, Adresse")
    check(not any(z.startswith("L3") for z in zeilen) and "N+4930123 3" not in zeilen, "inaktiv fehlt")
    check("geh:eim" not in t and d["leitungen"][0]["kennwort"] not in t, "kein Kennwort")


def test_kamailio_uacreg():
    d = T.pruefen(doc(leitung(), leitung(id=2, name="Easybell", anmeldung=False, kennwort="", nummern=["+4961879990"]),
                      leitung(id=3, name="Digest", anmeldung=False, kennwort="x", benutzer="k3", nummern=["+4930123"])),
                  geheim=GEHEIM)
    u = T.kamailio_uacreg(d, GEHEIM, "203.0.113.5")
    zeilen = u.splitlines()
    check(len(zeilen) == 2, "nur Leitungen mit Kennwort")
    f = zeilen[0].split("\t")
    check(f[0] == "tk1" and f[1] == "konto1" and f[2] == "sip.giganetz.de", "uuid, Benutzer, Domain")
    check(f[7] == "600" and zeilen[1].split("\t")[7] == "0", "expires 0 ohne Anmeldung")
    check(f[5] == "geh:eim \\x", "Kennwort im Klartext")
    check(f[6] == "sip:sip.giganetz.de:5060;transport=udp", "Proxy")
    check(f[11] == "203.0.113.5:5080", "Contact-Adresse")


for name, f in list(globals().items()):
    if name.startswith("test_"):
        f()
print("alles gut")
