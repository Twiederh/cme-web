"""Spracherkennung (sprache_dienst.py): Zielliste, Bewertung, Treffer und AEAP-Nachrichten, ohne Vosk und ohne Netz"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import sprache_dienst as sd


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# --- ziele_lesen
check(sd.ziele_lesen("thomas:21|chef:1") == {"thomas": "21", "chef": "1"}, "ziele_lesen: zwei Ziele")
check(sd.ziele_lesen("") == {}, "ziele_lesen: leer")
check(sd.ziele_lesen("thomas:21||:3|chef:|kaputt|x:1:2| Küche : 22 ") == {"thomas": "21", "küche": "22"},
      "ziele_lesen: leere und kaputte Teile übersprungen, klein, ohne Leerzeichen am Rand")
check(sd.ziele_lesen("frau müller:23") == {"frau müller": "23"}, "ziele_lesen: zwei Wörter")
check(sd.ziele_lesen("Thomas:21|THOMAS:22") == {"thomas": "21"}, "ziele_lesen: erstes gewinnt")

# --- bewertung
check(sd.bewertung({"result": [{"word": "thomas", "conf": 0.9}]}) == 900, "bewertung: ein Wort")
check(sd.bewertung({"result": [{"word": "frau", "conf": 1.0}, {"word": "müller", "conf": 0.5}]}) == 750,
      "bewertung: Mittel")
check(sd.bewertung({"result": []}) == 0 and sd.bewertung({}) == 0, "bewertung: nichts erkannt")
check(isinstance(sd.bewertung({"result": [{"conf": 0.3333}]}), int), "bewertung: int")

# --- treffer
check(sd.treffer({"thomas": "21"}, "thomas", 900) == ("21", 900), "treffer: bekanntes Wort")
check(sd.treffer({"thomas": "21"}, "bananenbrot", 900) is None, "treffer: unbekanntes Wort")
check(sd.treffer({"thomas": "21"}, "[unk]", 900) is None, "treffer: [unk]")
check(sd.treffer({"thomas": "21"}, "", 900) is None, "treffer: leer")
check(sd.treffer({"thomas": "21"}, "[unk] Thomas", 700) == ("21", 700), "treffer: [unk] und Groß/Klein")

# --- grammatik
g = json.loads(sd.grammatik({"thomas": "21", "frau müller": "23"}))
check(g == ["thomas", "frau müller", "[unk]"], "grammatik: Wörter und [unk]")

# --- Wortschatz (ohne Vosk: Liste eingesetzt)
WORTSCHATZ = {"thomas", "tobias", "küche", "verkauf", "ja", "frau", "müller"}
sd.kennt = WORTSCHATZ.__contains__
check(sd.unbekannt(["thomas", "kueche", "frau müller", "frau maier"]) == ["kueche", "frau maier"],
      "unbekannt: Wörter außerhalb des Wortschatzes, auch in Einträgen aus mehreren Wörtern")
check(sd.http_antwort("/") == (200, {"ok": True}), "HTTP /: ok")
check(sd.http_antwort("/woerter?w=Thomas,kueche,%20frau%20maier%20,") == (200, {"unbekannt": ["kueche", "frau maier"]}),
      "HTTP /woerter: unbekannte Wörter")
check(sd.http_antwort("/woerter") == (200, {"unbekannt": []}), "HTTP /woerter ohne w")
check(sd.http_antwort("/x")[0] == 404, "HTTP: unbekannter Pfad 404")

# --- AEAP-Sitzung ohne Vosk
gesendet = []


class OhneVosk(sd.Sitzung):
    def erkenner(self):
        return None

    def frei_erkenner(self):
        return None


s = OhneVosk(gesendet.append)
s.text(json.dumps({"request": "setup", "id": "a", "version": "0.1.0", "codecs": [{"name": "slin"}]}))
check(json.loads(gesendet[-1]) == {"response": "setup", "id": "a", "codecs": [{"name": "slin"}]}, "setup: slin")
check(s.rate == 16000, "setup: 16 kHz (aeap.conf codecs=slin16)")
s.text(json.dumps({"request": "setup", "id": "b", "codecs": [{"name": "slin"}], "params": {"rate": "8000"}}))
check(s.rate == 8000, "setup: Rate aus params")
s.text(json.dumps({"request": "setup", "id": "c", "codecs": [{"name": "ulaw"}]}))
check("error_msg" in json.loads(gesendet[-1]) and json.loads(gesendet[-1])["id"] == "c", "setup: ulaw abgelehnt")
import io, logging
protokoll = io.StringIO()
logging.getLogger("sprache").addHandler(logging.StreamHandler(protokoll))
logging.getLogger("sprache").setLevel(logging.INFO)
s.text(json.dumps({"request": "set", "id": "d0", "params": {"ziele": "thomas:21|kueche:22"}}))
check("Sprache: Wort nicht im Wortschatz: kueche" in protokoll.getvalue()
      and "Wortschatz: thomas" not in protokoll.getvalue(), "set ziele: unbekanntes Wort im Protokoll")
s.text(json.dumps({"request": "set", "id": "d", "params": {"ziele": "thomas:21|ja:1"}}))
check(json.loads(gesendet[-1]) == {"response": "set", "id": "d"}, "set: Antwort")
check(s.ziele == {"thomas": "21", "ja": "1"}, "set: ziele übernommen")
s.text(json.dumps({"request": "set", "id": "e", "params": {"dtmf": "21"}}))
check(json.loads(gesendet[-1]) == {"response": "set", "id": "e"}, "set dtmf: Antwort")
s.text(json.dumps({"request": "get", "id": "f", "params": ["results"]}))
check(json.loads(gesendet[-1]) == {"response": "get", "id": "f", "params": {"results": []}}, "get results: leer")
s.text(json.dumps({"request": "get", "id": "g", "params": ["ziele"]}))
check(json.loads(gesendet[-1])["params"] == {"ziele": "thomas:21|ja:1"}, "get ziele")
n = len(gesendet)
s.text(json.dumps({"response": "set", "id": "x"}))
check(len(gesendet) == n, "Antwort von Asterisk: keine Gegenantwort")
s.text("kein json")
check(len(gesendet) == n, "kaputtes JSON: still")
for kaputt, art in (({"request": "set", "id": "k1", "params": ["ziele"]}, "set"),
                    ({"request": "get", "id": "k2", "params": {"results": 1}}, "get"),
                    ({"request": "get", "id": "k3", "params": []}, "get"),
                    ({"request": "setup", "id": "k4", "codecs": "slin"}, "setup"),
                    ({"request": "setup", "id": "k5", "codecs": [{"name": "slin"}], "params": ["rate"]}, "setup")):
    s.text(json.dumps(kaputt))
    a = json.loads(gesendet[-1])
    check(a.get("response") == art and a.get("id") == kaputt["id"] and "error_msg" in a, f"falsche params: Fehler {a}")
check(s.rate == 8000, "falsches setup ändert nichts")

# Ergebnis an Asterisk (oben kam "set dtmf": erst ein neues "set ziele" lässt wieder Ergebnisse zu)
s.text(json.dumps({"request": "set", "id": "d2", "params": {"ziele": "thomas:21|ja:1"}}))
s.ergebnis({"text": "thomas", "result": [{"word": "thomas", "conf": 0.8}]})
m = json.loads(gesendet[-1])
check(m["request"] == "set" and m["id"] and m["params"]["results"] == [
    {"text": "21", "score": 800, "grammar": "sprache", "best": 0}], f"Ergebnis: {m}")
check(s.letzte == [{"text": "21", "score": 800, "grammar": "sprache", "best": 0}], "Ergebnis gemerkt")
n = len(gesendet)
s.ergebnis({"text": "", "result": []})
check(len(gesendet) == n, "nichts gehört: nichts an Asterisk")
# [unk] ohne Erkenner ohne Grammatik (kein Beleg für ein Wort): verworfen
s.ergebnis({"text": "[unk]", "result": [{"word": "[unk]", "conf": 0.9}]})
check(len(gesendet) == n and s.letzte == [], "[unk] ohne Gegenprobe: nichts an Asterisk")

# gesprochen() – Dauer der Wörter des Erkenners ohne Grammatik
check(sd.gesprochen(None) == 0 and sd.gesprochen({"text": ""}) == 0, "gesprochen: nichts")
check(abs(sd.gesprochen({"result": [{"word": "bananen", "start": 0.24, "end": 0.66},
                                    {"word": "brot", "start": 0.66, "end": 1.08}]}) - 0.84) < 1e-9, "gesprochen: Spanne")
check(sd.gesprochen({"result": [{"word": "[unk]", "start": 0, "end": 2}]}) == 0, "gesprochen: [unk] zählt nicht")
check(sd.gesprochen({"result": [{"word": "x"}]}) == 0, "gesprochen: kaputte Zeiten")


class MitFrei(OhneVosk):
    """frei liefert ein festes Ergebnis des Erkenners ohne Grammatik"""
    def __init__(self, senden, frei_erg):
        super().__init__(senden)
        self.frei = type("F", (), {"FinalResult": lambda _s: json.dumps(frei_erg), "Reset": lambda _s: None})()


def unk_mit(frei_erg):
    raus = []
    x = MitFrei(raus.append, frei_erg)
    x.ziele = {"thomas": "21"}
    x.ergebnis({"text": "[unk]", "result": [{"word": "[unk]", "conf": 0.9}]})
    return raus, x


# gesprochen, aber kein Wort der Liste: Ergebnis ohne Text (Wählplan: keine Zeile → ungültig wie eine falsche Taste)
raus, x = unk_mit({"text": "bananen brot", "result": [{"word": "bananen", "start": 0.24, "end": 0.66},
                                                      {"word": "brot", "start": 0.66, "end": 1.08}]})
m = json.loads(raus[-1]) if raus else {}
check(len(raus) == 1 and m["request"] == "set" and m["params"]["results"] == [
    {"text": "", "score": 0, "grammar": "sprache", "best": 0}], f"unbekanntes Wort: leeres Ergebnis {m}")
check(x.letzte == m["params"]["results"], "kein Treffer gemerkt")
# Geräusch: kein Wort (Husten, Rauschen) oder zu kurz ("ja" 0,3 s): verworfen, Ansage läuft weiter
for frei_erg, was in (({"text": ""}, "kein Wort"),
                      ({"text": "ja", "result": [{"word": "ja", "start": 0.21, "end": 0.51}]}, "0,3 s")):
    raus, x = unk_mit(frei_erg)
    check(raus == [] and x.letzte == [], f"[unk] bei {was}: verworfen")
# Treffer brauchen keine Gegenprobe der Dauer
raus = []
x = MitFrei(raus.append, {"text": ""})
x.ziele = {"thomas": "21"}
x.ergebnis({"text": "thomas", "result": [{"word": "thomas", "conf": 1.0}]})
check(len(raus) == 1 and json.loads(raus[0])["params"]["results"][0]["text"] == "21", "Treffer ohne Gegenprobe-Wort")

# nach einer Taste: kein Ergebnis bis zum nächsten "set ziele"
raus = []
x = MitFrei(raus.append, {"text": "thomas", "result": [{"word": "thomas", "start": 0.1, "end": 0.6}]})
x.text(json.dumps({"request": "set", "id": "t1", "params": {"ziele": "thomas:21"}}))
x.text(json.dumps({"request": "set", "id": "t2", "params": {"dtmf": "2"}}))
check(x.tasten, "dtmf merkt Taste")
raus.clear()
x.ergebnis({"text": "thomas", "result": [{"word": "thomas", "conf": 1.0}]})
x.ergebnis({"text": "[unk]", "result": [{"word": "[unk]", "conf": 1.0}]})
check(raus == [] and x.letzte == [], "nach Taste: kein Ergebnis")
x.text(json.dumps({"request": "set", "id": "t3", "params": {"ziele": "thomas:21"}}))
check(not x.tasten, "set ziele setzt die Taste zurück")
raus.clear()
x.ergebnis({"text": "thomas", "result": [{"word": "thomas", "conf": 1.0}]})
check(len(raus) == 1, "nach neuem set ziele: wieder Ergebnisse")

# --- hochrechnen 8 → 16 kHz
import array
aus, letzter = sd.hochrechnen(array.array("h", [100, 300]).tobytes(), 2, 0)
check(list(array.array("h", aus)) == [50, 100, 200, 300] and letzter == 300, "hochrechnen: linear, Faktor 2")
aus, _ = sd.hochrechnen(array.array("h", [-32768, 32767]).tobytes(), 2, 32767)
check(list(array.array("h", aus))[-1] == 32767, "hochrechnen: Grenzen")
s.text(json.dumps({"request": "setup", "id": "h", "codecs": [{"name": "slin"}], "params": {"rate": "11025"}}))
check("error_msg" in json.loads(gesendet[-1]), "setup: Rate, die nicht aufgeht, abgelehnt")

# --- Bewertung aus Alternativen und Gegenprobe ohne Grammatik
eins = {"alternatives": [{"text": "thomas", "confidence": 130.0}]}
check(sd.bewertung(eins) == 1000, "eine Alternative: 1000")
check(sd.bewertung({"alternatives": [{"text": "thomas", "confidence": 140.0}, {"text": "tobias", "confidence": 135.0}]})
      == 500, "Abstand 5: 500")
check(sd.bewertung({"alternatives": [{"text": "", "confidence": 323.7}, {"text": "thomas", "confidence": 323.4}]})
      == 30, "Abstand 0,3: 30")
check(sd.bewertung({"alternatives": [{"text": "a", "confidence": 1.0}, {"text": "b", "confidence": 90.0}]}) == 0,
      "nie unter 0")
check(sd.bewertung(eins, "thomas") == 1000, "Gegenprobe hört dasselbe: bleibt")
check(sd.bewertung(eins, "äh thomas bitte") == 1000, "Gegenprobe: Wort mitten im Satz")
check(sd.bewertung({"alternatives": [{"text": "tobias", "confidence": 130.0}]}, "tobi") == sd.UNSICHER_HOECHSTENS,
      "Gegenprobe hört etwas anderes: unsicher")
check(sd.bewertung({"alternatives": [{"text": "tobias", "confidence": 130.0}]}, "") == sd.UNSICHER_HOECHSTENS,
      "Gegenprobe hört nichts: unsicher")
check(sd.text_von(eins) == "thomas" and sd.text_von({"alternatives": []}) == "", "text_von")


# --- Erkenner zum Nachstellen: Wortende nur durch Stille
class Falsch:
    """AcceptWaveform liefert nie True (kein Ton nach dem Wort), PartialResult nach dem ersten Stück"""
    def __init__(self, text, ende=False):
        self.text, self.ende, self.stuecke, self.resets = text, ende, 0, 0

    def AcceptWaveform(self, daten):
        self.stuecke += 1
        return self.ende

    def PartialResult(self):
        return json.dumps({"partial": self.text if self.stuecke else ""})

    def Result(self):
        return json.dumps({"alternatives": [{"text": self.text, "confidence": 120.0}]})

    FinalResult = Result

    def Reset(self):
        self.resets += 1
        self.stuecke = 0


class MitFalsch(sd.Sitzung):
    def __init__(self, senden, wort, frei):
        super().__init__(senden)
        self._wort, self._frei = wort, frei

    def erkenner(self):
        return Falsch(self._wort)

    def frei_erkenner(self):
        f = Falsch(self._frei)
        f.Result = f.FinalResult = lambda: json.dumps(
            {"text": self._frei, "result": [{"word": w, "start": i, "end": i + 0.5} for i, w in enumerate(self._frei.split())]})
        return f


raus = []
z = MitFalsch(raus.append, "thomas", "thomas")
z.text(json.dumps({"request": "set", "id": "z", "params": {"ziele": "thomas:21|tobias:23"}}))
raus.clear()
z.stille()
check(raus == [], "Stille ohne angefangenes Wort: nichts")
z.ton(b"\0" * 640)
check(z.offen, "Wort angefangen: offen")
check(raus == [], "ohne Wortende kein Ergebnis")
z.stille()
r = json.loads(raus[-1])["params"]["results"][0]
check((r["text"], r["score"]) == ("21", 1000), f"Stille nach dem Wort: Ergebnis {r}")
check(not z.offen and z.rec.resets == 1 and z.frei.resets == 1, "danach zurückgesetzt")
z.stille()
check(len(raus) == 1, "zweite Stille: kein zweites Ergebnis")

raus.clear()
z = MitFalsch(raus.append, "tobias", "tobi")
z.text(json.dumps({"request": "set", "id": "z", "params": {"ziele": "thomas:21|tobias:23"}}))
raus.clear()
z.ton(b"\0" * 640)
z.stille()
r = json.loads(raus[-1])["params"]["results"][0]
check((r["text"], r["score"]) == ("23", sd.UNSICHER_HOECHSTENS), f"Gegenprobe anders: unsicher {r}")

# letzte wird bei jedem neuen Ergebnis geleert
z.rec.text, z._frei = "[unk]", "bananen"
z.ton(b"\0" * 640)
z.stille()
check(z.letzte == [{"text": "", "score": 0, "grammar": "sprache", "best": 0}],
      f"neues Ergebnis ohne Treffer: letzte ohne Ziel {z.letzte}")


# --- freier Erkenner schließt den Satz selbst ab (AcceptWaveform True): sein Ergebnis zählt in der Gegenprobe
class FreiFertig(Falsch):
    """schließt mit dem ersten Stück ab; FinalResult danach leer, wie Vosk nach Result()"""
    def AcceptWaveform(self, daten):
        self.stuecke += 1
        return self.stuecke == 1

    def Result(self):
        return json.dumps({"text": "thomas", "result": [{"word": "thomas", "start": 0.1, "end": 0.6}]})

    def FinalResult(self):
        return json.dumps({"text": ""})


class MitFreiFertig(MitFalsch):
    def frei_erkenner(self):
        return FreiFertig("thomas")


raus = []
z = MitFreiFertig(raus.append, "thomas", "thomas")
z.text(json.dumps({"request": "set", "id": "z", "params": {"ziele": "thomas:21|tobias:23"}}))
raus.clear()
z.ton(b"\0" * 640)
z.stille()
r = json.loads(raus[-1])["params"]["results"][0]
check((r["text"], r["score"]) == ("21", 1000), f"freier Erkenner schon fertig: Gegenprobe zählt, nicht auf 500 gedeckelt {r}")
check(z.frei_teile == [], "Teile nach dem Ergebnis zurückgesetzt")
check(sd.frei_zusammen([{"text": "a", "result": [1]}, {"text": ""}, {"text": "b"}]) == {"text": "a b", "result": [1]}, "frei_zusammen")
