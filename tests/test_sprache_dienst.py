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

# --- AEAP-Sitzung ohne Vosk
gesendet = []


class OhneVosk(sd.Sitzung):
    def erkenner(self):
        return None


s = OhneVosk(gesendet.append)
s.text(json.dumps({"request": "setup", "id": "a", "version": "0.1.0", "codecs": [{"name": "slin"}]}))
check(json.loads(gesendet[-1]) == {"response": "setup", "id": "a", "codecs": [{"name": "slin"}]}, "setup: slin")
check(s.rate == 16000, "setup: 16 kHz (aeap.conf codecs=slin16)")
s.text(json.dumps({"request": "setup", "id": "b", "codecs": [{"name": "slin"}], "params": {"rate": "8000"}}))
check(s.rate == 8000, "setup: Rate aus params")
s.text(json.dumps({"request": "setup", "id": "c", "codecs": [{"name": "ulaw"}]}))
check("error_msg" in json.loads(gesendet[-1]) and json.loads(gesendet[-1])["id"] == "c", "setup: ulaw abgelehnt")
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

# Ergebnis an Asterisk
s.ergebnis({"text": "thomas", "result": [{"word": "thomas", "conf": 0.8}]})
m = json.loads(gesendet[-1])
check(m["request"] == "set" and m["id"] and m["params"]["results"] == [
    {"text": "21", "score": 800, "grammar": "sprache", "best": 0}], f"Ergebnis: {m}")
check(s.letzte == [{"text": "21", "score": 800, "grammar": "sprache", "best": 0}], "Ergebnis gemerkt")
n = len(gesendet)
s.ergebnis({"text": "bananenbrot", "result": [{"word": "bananenbrot", "conf": 0.9}]})
s.ergebnis({"text": "", "result": []})
check(len(gesendet) == n, "kein Treffer: nichts an Asterisk")

# --- hochrechnen 8 → 16 kHz
import array
aus, letzter = sd.hochrechnen(array.array("h", [100, 300]).tobytes(), 2, 0)
check(list(array.array("h", aus)) == [50, 100, 200, 300] and letzter == 300, "hochrechnen: linear, Faktor 2")
aus, _ = sd.hochrechnen(array.array("h", [-32768, 32767]).tobytes(), 2, 32767)
check(list(array.array("h", aus))[-1] == 32767, "hochrechnen: Grenzen")
s.text(json.dumps({"request": "setup", "id": "h", "codecs": [{"name": "slin"}], "params": {"rate": "11025"}}))
check("error_msg" in json.loads(gesendet[-1]), "setup: Rate, die nicht aufgeht, abgelehnt")
