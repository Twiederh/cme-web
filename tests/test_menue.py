"""Gemeinsamer Kern der Ansagemenüs (menue.py) und der unveränderte Wählplan mit CME"""
import difflib, json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
import menue
import vmapps
from menue import MenueFehler, Sprache, ivr_ziele, kontexte, pruefen

DATEN = Path(__file__).parent / "daten"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, *teile):
    try:
        f()
    except MenueFehler as e:
        return all(t in str(e) for t in teile)
    return False


# --- Wählplan mit CME gleich dem aufgenommenen
vorher = json.loads((DATEN / "ivr-cme-vorher.json").read_text())
soll = (DATEN / "ivr-cme-vorher.conf").read_text()
with tempfile.TemporaryDirectory() as tmp:
    for i in vorher["mit_ansage"]:
        (Path(tmp) / f"ivr-{i}.wav").write_bytes(b"x")
    ist = vmapps.wahlplan(vorher["apps"], vorher["durchwahl"], Path(tmp), lambda n: f"mb{n}")
if ist != soll:
    print("".join(difflib.unified_diff(soll.splitlines(True), ist.splitlines(True), "vorher", "jetzt")))
check(ist == soll, "Wählplan mit CME unverändert")
check(vmapps.AppError is MenueFehler, "AppError ist MenueFehler")

# --- pruefen
MENUES = [{"id": 1, "name": "A", "keys": {}}, {"id": 2, "name": "B", "keys": {}}]
ZIELE = {"dial": (lambda t: t.isdigit(), "Zielnummer fehlt."),
         "voicemail": (lambda t: t == "21", "Postfach auswaehlen.")}


def p(body, eigenes=None, ziele=ZIELE, frei=lambda n: None, pflicht=False):
    return pruefen({"name": "Neu", **body}, MENUES, eigenes, ziele, frei, pflicht)


check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": "1"}}}, MENUES[0]), "wiederholen"),
      "Untermenü auf sich selbst abgelehnt")
check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": "9"}}}), "Untermenue auswaehlen"),
      "unbekanntes Untermenü abgelehnt")
check(p({"keys": {"1": {"action": "ivr", "target": "2"}}}, MENUES[0])["keys"]["1"] == {"action": "ivr", "target": "2"},
      "Untermenü erlaubt")
check(p({"keys": {"1": {"action": "ivr", "target": "02"}}}, MENUES[0])["keys"]["1"] == {"action": "ivr", "target": "2"},
      "Untermenü 02 wird zu 2")
for t in ("١", "٢", "²", "+2", "-2"):
    check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": t}}}, MENUES[0]), "Untermenue auswaehlen"), f"Untermenü {t!r} abgelehnt")
check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": "01"}}}, MENUES[0]), "wiederholen"), "01 ist dasselbe Menü")
check(fehler(lambda: p({"timeout": "0"}), "Wartezeit"), "Wartezeit 0 abgelehnt")
check(fehler(lambda: p({"timeout": 31}), "Wartezeit"), "Wartezeit 31 abgelehnt")
for falsch in ([5], {"a": 1}, "x"):
    check(fehler(lambda: p({"timeout": falsch}), "Zahlen") and fehler(lambda: p({"repeats": falsch}), "Zahlen"),
          f"Wartezeit/Wiederholungen {falsch!r} abgelehnt")
check(fehler(lambda: p({"repeats": 6}), "Wiederholungen"), "Wiederholungen 6 abgelehnt")
r = p({})
check(r["on_timeout"] == {"action": "hangup"} and r["on_invalid"] == {"action": "hangup"}, "Vorgabe hangup")
check(r["timeout"] == 5 and r["repeats"] == 2 and "id" not in r, "Vorgaben, keine id")
check(fehler(lambda: p({"on_invalid": {"action": "repeat"}}), "ungueltige Aktion"), "repeat bei Falsche Eingabe abgelehnt")
check(p({"keys": {"9": {"action": "repeat"}}})["keys"]["9"] == {"action": "repeat", "target": ""}, "repeat auf Taste erlaubt")
check(fehler(lambda: p({"keys": {"1": {"action": "queue", "target": "q1"}}}), "ungueltige Aktion"),
      "Aktion nicht in ziele abgelehnt")
check(fehler(lambda: p({"keys": {"1": {"action": "dial", "target": "x"}}}), "Taste 1", "Zielnummer fehlt"),
      "Ziel ungültig: Text des Ziels")
check(fehler(lambda: p({"name": ""}), "Name"), "Name Pflicht")
check(fehler(lambda: p({}, pflicht=True), "Rufnummer"), "Nummer Pflicht")
check(p({}, pflicht=False)["number"] == "", "Nummer optional")
gesehen = []
check(p({"number": " 200 "}, frei=gesehen.append)["number"] == "200" and gesehen == ["200"], "nummer_frei bekommt Nummer")


def belegt(n):
    raise MenueFehler("belegt")


check(fehler(lambda: p({"number": "200"}, frei=belegt), "belegt"), "nummer_frei wirft")

# --- kontexte
AUF = {"on_timeout": {"action": "hangup"}, "on_invalid": {"action": "hangup"}}
kreis = [{"id": 1, "name": "Eins", "keys": {"1": {"action": "ivr", "target": "2"}}, **AUF},
         {"id": 2, "name": "Zwei", "keys": {"1": {"action": "ivr", "target": "1"}}, "direct": True, **AUF}]
z = kontexte(kreis, ["21"], lambda a: [f"Goto({a['action']},{a.get('target', '')})"], lambda m: "beep", vorspann=["Set(X=1)"])
check(z.count("[ivr-1]") == 1 and z.count("[ivr-2]") == 1, "Kreis: beide Kontexte je einmal")
check(z[z.index("[ivr-1]") + 1:z.index("[ivr-1]") + 3] == ["exten => s,1,Answer()", " same => n,Set(X=1)"], "Vorspann nach Answer")
check("exten => 21,1,Goto(dial,21)" in z, "Durchwahl über aktion(dial)")
check("exten => 1,1,Goto(ivr,2)" in z, "Taste")

# --- ivr_ziele
m = {"keys": {"1": {"action": "ivr", "target": "2"}, "2": {"action": "dial", "target": "3"}},
     "on_timeout": {"action": "ivr", "target": "4"}, "on_invalid": {"action": "ivr", "target": "5"}}
check(ivr_ziele(m) == {"2", "4", "5"}, "ivr_ziele: Tasten, Timeout, Invalid")
check(ivr_ziele({"keys": {}, "on_timeout": {"action": "hangup"}}) == set(), "ivr_ziele leer")

# --- Sprache
with tempfile.TemporaryDirectory() as tmp:
    s = Sprache(Path(tmp))
    check(s.info()["available"] is True, "Sprache: Ersatz verfügbar")
    check(len(s.info()["voices"]) == len(menue.STIMMEN), "Sprache: Stimmenliste")
    w = s.vorlesen("Hallo", "de_DE-thorsten-medium", 1.0)
    check(w[:4] == b"RIFF" and len(w) > 40000, "vorlesen liefert WAV")
    check(s.eingabe({"text": " Hallo  Welt "}) == ("Hallo Welt", "de_DE-thorsten-medium", 1.0), "eingabe normalisiert")
    check(fehler(lambda: s.eingabe({"text": ""}), "Text fehlt"), "leerer Text")
    check(fehler(lambda: s.eingabe({"text": "x" * 1501}), "1500"), "Text zu lang")
    check(fehler(lambda: s.eingabe({"text": "a", "speed": 1.5}), "Tempo"), "Tempo 1,5")
    check(fehler(lambda: s.eingabe({"text": "a", "voice": "x"}), "Stimme"), "unbekannte Stimme")
