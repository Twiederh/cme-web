"""Domain-Regeln (domains.py): Normalisieren, Prüfen, Zeilen für sip-aliases.
Start: tests/run.sh test_domains"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import domains as D


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def test_normalisieren():
    check(D.normalisieren(" Fremd.TEST. ") == "fremd.test", "Kleinschreibung, Punkt, Leerraum")
    check(D.normalisieren("*.Example.com") == "*.example.com", "Stern bleibt")
    check(D.normalisieren("bücher.de") == "xn--bcher-kva.de", "IDN als Punycode")
    for schlecht in ("1.2.3.4", "*", "*.com", "a b.de", "", "example", "-x.de", "x..de"):
        try:
            D.normalisieren(schlecht)
            raise SystemExit(f"angenommen: {schlecht}")
        except ValueError as e:
            assert "Keine gültige Domain" in str(e), str(e)
    check(True, "ungültige Einträge abgelehnt")


def test_regel():
    r = D.pruefen_regel({"modus": "ausser", "liste": "*.example.com, Spam.TEST; spam.test"})
    check(r == {"modus": "ausser", "liste": ["*.example.com", "spam.test"]}, "Regel normalisiert")
    eig = ["anlage.test", "sip.anlage.test"]
    check(D.erlaubt(r, "a.example.com", eig) == (False, "gesperrt durch *.example.com"), "Unterdomain gesperrt")
    check(D.erlaubt(r, "example.com", eig)[0] is True, "*.x trifft x nicht")
    check(D.erlaubt(r, "badexample.com", eig)[0] is True, "*.x trifft fooexample nicht")
    check(D.erlaubt(r, "SPAM.test.", eig)[0] is False, "Schreibweise egal")
    nur = D.pruefen_regel({"modus": "nur", "liste": []})
    check(D.erlaubt(nur, "fremd.test", eig) == (False, "nicht in der Liste"), "nur mit leerer Liste sperrt alles")
    check(D.erlaubt(D.pruefen_regel({"modus": "ausser", "liste": ["anlage.test"]}), "anlage.test", eig)
          == (True, "eigene Domain"), "eigene Domain immer erlaubt")
    check(D.erlaubt({"modus": "alle", "liste": []}, "x.de", eig) == (True, ""), "alle")
    nur2 = D.pruefen_regel({"modus": "nur", "liste": ["*.partner.de", "a.de"]})
    check(D.erlaubt(nur2, "x.partner.de", eig) == (True, "erlaubt durch *.partner.de"), "erlaubt durch Muster")
    check(D.erlaubt(nur2, "a.de", eig) == (True, "erlaubt durch a.de"), "erlaubt durch Eintrag")
    check(D.erlaubt(nur2, "partner.de", eig) == (False, "nicht in der Liste"), "nur: Basis nicht erlaubt")
    check(D.zeilen(r) == ["@m ausser", "@x *.example.com", "@x spam.test"], "Zeilen")
    check(D.zeilen({"modus": "alle", "liste": ["a.de"]}) == [], "alle: keine Zeilen")
    check(D.zeilen(nur) == ["@m nur"], "nur ohne Liste")


def test_grenzen():
    for schlecht in ({"modus": "x", "liste": []}, {"modus": "nur", "liste": [f"a{i}.de" for i in range(201)]}):
        try:
            D.pruefen_regel(schlecht)
            raise SystemExit("angenommen")
        except ValueError:
            pass
    check(len(D.pruefen_regel({"modus": "nur", "liste": [f"a{i}.de" for i in range(200)]})["liste"]) == 200, "200 gehen")
    check(D.pruefen_regel({"liste": ["a.de"]})["modus"] == "alle", "Standardmodus alle")


test_normalisieren()
test_regel()
test_grenzen()
print("ok")
