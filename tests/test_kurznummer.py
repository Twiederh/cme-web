"""Kurznummern für externe Rufnummern (kurznummer.py)"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kurznummer
from kurznummer import KurzError, aus_muster, eingabe, frei, muster_normal, pruefen, vorschau


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, *a) -> str:
    try:
        f(*a)
    except KurzError as e:
        return str(e)
    return ""


check(aus_muster("XXX", "+4961874191286") == "286", "XXX nimmt die letzten drei Ziffern")
check(aus_muster("1XX", "+4961874191078") == "178", "1XX ersetzt die erste Stelle")
check(aus_muster("XXXX", "+4961874191286") == "1286", "XXXX nimmt vier Ziffern")
check(aus_muster("2X3", "+4961874191286") == "283", "X an derselben Stelle vom Ende")

check(eingabe(" xxx ", "+4961874191286") == "286", "Kleinbuchstaben und Leerzeichen")
check(eingabe("", "+4961874191286") == "", "leer = keine Kurznummer")
check(eingabe("345", "+4961874191286") == "345", "feste Zahl")
check("beginnt mit 0" in fehler(eingabe, "XXX", "+4961874191078"), "0 vorn abgelehnt mit Hinweis")
check("1XX" in fehler(eingabe, "XXX", "+4961874191078"), "Hinweis nennt 1XX")

for k in ("112", "110", "119", "12", "12345", "12a", "0123", ""):
    check(fehler(pruefen, k) != "", f"pruefen lehnt {k!r} ab")
check(pruefen("120") == "120" and pruefen("9999") == "9999", "120 und 9999 gehen")
check(fehler(pruefen, "112") == "Kurznummer 112: 110 bis 119 sind gesperrt.", "Text bei 11x")

check(fehler(frei, "286", {"286": "Anschluss Müller"}) == "Kurznummer 286 ist schon Anschluss Müller.", "Konflikt nennt die Belegung")
check(fehler(frei, "287", {"286": "Anschluss Müller"}) == "", "frei")

for m in ("0XX", "XX", "XXXXX", "XAX", "X X"):
    check(fehler(muster_normal, m) != "", f"Muster {m!r} abgelehnt")
check(muster_normal(" xxx ") == "XXX" and muster_normal("") == "" and muster_normal("1XX") == "1XX", "Muster normalisiert")

v = vorschau([{"e164": "+491", "kurz": "201"}, {"e164": "+4961874191286", "kurz": ""},
              {"e164": "+4969111286", "kurz": None}, {"e164": "+4961874191078", "kurz": ""}], "XXX", {})
check([e["e164"] for e in v] == ["+4961874191286", "+4969111286", "+4961874191078"], "nur Rufnummern ohne Kurznummer")
check(v[0] == {"e164": "+4961874191286", "kurz": "286", "fehler": ""}, "erste bekommt 286")
check(v[1]["kurz"] == "286" and v[1]["fehler"] == "Kurznummer 286 ist schon Kurznummer von +4961874191286.", "zweite 286 im Konflikt")
check(v[2]["kurz"] == "078" and "beginnt mit 0" in v[2]["fehler"], "078 im Konflikt")
v = vorschau([{"e164": "+4961874191286", "kurz": ""}], "XXX", {"286": "Anschluss Müller"})
check(v[0]["fehler"] == "Kurznummer 286 ist schon Anschluss Müller.", "Belegung zählt in der Vorschau")
v = vorschau([{"e164": "+491", "kurz": "286"}, {"e164": "+4961874191286", "kurz": ""}], "XXX", {})
check("Kurznummer von +491" in v[0]["fehler"], "vorhandene Kurznummern zählen als belegt")
check(vorschau([{"e164": "+4961874191286", "kurz": ""}], "", {}) == [], "ohne Muster keine Vorschau")

import db
with tempfile.TemporaryDirectory() as d:
    b = db.Db(d)
    check(kurznummer.standard(b) == "", "ohne Dokument kein Standard")
    check(kurznummer.standard_setzen(b, "1xx") == "1XX" and kurznummer.standard(b) == "1XX", "Standard gespeichert")
    check(fehler(kurznummer.standard_setzen, b, "0XX") != "" and kurznummer.standard(b) == "1XX", "ungültiges Muster ändert nichts")
    check(kurznummer.standard_setzen(b, "") == "" and kurznummer.standard(b) == "", "Standard löschen")
