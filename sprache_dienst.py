#!/usr/bin/env python3
"""Spracherkennung für die Ansagemenüs: AEAP-Server (Asterisk res_speech_aeap, Protokoll speech_to_text) mit Vosk.

Asterisk verbindet sich je SpeechCreate() per WebSocket (Unterprotokoll speech_to_text) und schickt JSON als Text,
den Ton als Binärrahmen (slin, Rate laut aeap.conf: codecs=slin16 → 16 kHz). Ablauf (geprüft gegen den Quelltext
von Asterisk 20.6, res/res_speech_aeap.c):
  setup  {"request":"setup","id":…,"version":"0.1.0","codecs":[{"name":"slin"}],"params":{…}}
         Antwort mit demselben Codec-Namen, sonst lehnt Asterisk ab. Der Name sagt nichts über die Rate (slin16
         heißt auch "slin"), deshalb gilt 16000 oder params.rate (aeap.conf: @rate=…).
  set    {"request":"set","params":{"ziele":"wort:ext|…"}} aus Set(SPEECH_ENGINE(ziele)=…), ebenso "dtmf" nach
         Tasten in SpeechBackground. Antwort binnen 1 s, sonst meldet Asterisk einen Fehler.
  get    {"request":"get","params":["results"]} → {"response":"get","params":{"results":[…]}}
Ergebnis: Der Dienst schickt selbst {"request":"set","params":{"results":[{"text","score","grammar","best"}]}};
Asterisk setzt den Zustand auf DONE, SpeechBackground bricht die Ansage ab.
Text = Extension aus ziele, Bewertung 0–1000, Grammatik "sprache". Kein Treffer: nichts.
Aufnahmen werden nicht gespeichert, protokolliert wird je Ergebnis nur Menü, Wort, Bewertung.
"""
import array
import asyncio
import json
import logging
import os
import uuid

PORT = int(os.environ.get("SPRACHE_PORT", "9091"))
MODELL = os.environ.get("SPRACHE_MODELL", "/opt/vosk/de")
GRAMMATIK = "sprache"
MODELL_RATE = 16000              # das kleine deutsche Modell; Vosk rechnet selbst nicht um
log = logging.getLogger("sprache")
_modell = None


def ziele_lesen(text: str) -> dict:
    """"wort:ext|wort:ext" → {wort: ext}; Wörter klein, leere und kaputte Teile fallen heraus, das erste gewinnt"""
    ziele = {}
    for teil in (text or "").split("|"):
        wort, sep, ext = teil.partition(":")
        wort, ext = " ".join(wort.split()).lower(), ext.strip()
        if sep and wort and ext and ":" not in ext and wort not in ziele:
            ziele[wort] = ext
    return ziele


def bewertung(ergebnis: dict) -> int:
    """Mittel der Wort-Bewertungen von Vosk × 1000"""
    worte = ergebnis.get("result") or []
    if not worte:
        return 0
    return int(round(sum(float(w.get("conf", 0)) for w in worte) / len(worte) * 1000))


def treffer(ziele: dict, text: str, punkte: int):
    """(Extension, Bewertung) oder None; [unk] zählt nicht"""
    wort = " ".join(w for w in (text or "").lower().split() if w != "[unk]")
    return (ziele[wort], punkte) if wort in ziele else None


def hochrechnen(daten: bytes, faktor: int, vorher: int = 0) -> tuple[bytes, int]:
    """slin um einen ganzzahligen Faktor hochrechnen (linear), vorher = letzter Wert des vorigen Stücks"""
    ein, aus = array.array("h", daten[:len(daten) // 2 * 2]), array.array("h")
    for s in ein:
        aus.extend(vorher + (s - vorher) * j // faktor for j in range(1, faktor + 1))
        vorher = s
    return aus.tobytes(), vorher


def grammatik(ziele: dict) -> str:
    return json.dumps(list(ziele) + ["[unk]"], ensure_ascii=False)


class Sitzung:
    """Eine Verbindung von Asterisk (ein SpeechCreate). senden(str) schickt JSON als Textrahmen."""

    def __init__(self, senden):
        self.senden = senden
        self.rate = 16000
        self.ziele: dict = {}
        self.werte: dict = {}
        self.menue = ""
        self.letzte: list = []
        self.rec = None
        self._vorher = 0

    def _schicke(self, **m) -> None:
        self.senden(json.dumps(m, ensure_ascii=False))

    def erkenner(self):
        import vosk
        rec = vosk.KaldiRecognizer(modell(), MODELL_RATE, grammatik(self.ziele))
        rec.SetWords(True)
        return rec

    def text(self, roh: str) -> None:
        try:
            m = json.loads(roh)
        except ValueError:
            return
        if not isinstance(m, dict) or "request" not in m:
            return                                   # Antworten von Asterisk auf unser "set results"
        art, mid = m.get("request"), m.get("id")
        if art == "setup":
            codec = ((m.get("codecs") or [{}])[0] or {}).get("name", "")
            if codec != "slin":
                return self._schicke(response="setup", id=mid, error_msg=f"Codec {codec} nicht unterstützt")
            params = m.get("params") or {}
            try:
                rate = int(params.get("rate", self.rate))
            except (TypeError, ValueError):
                rate = 0
            if rate <= 0 or MODELL_RATE % rate:
                return self._schicke(response="setup", id=mid, error_msg=f"Rate {rate} nicht unterstützt")
            self.rate = rate
            return self._schicke(response="setup", id=mid, codecs=[{"name": codec}])
        if art == "set":
            for name, wert in (m.get("params") or {}).items():
                wert = "" if wert is None else str(wert)
                self.werte[name] = wert
                if name == "ziele":
                    self.ziele = ziele_lesen(wert)
                    self.letzte = []
                    self.rec = self.erkenner() if self.ziele else None
                elif name == "menue":
                    self.menue = wert
            return self._schicke(response="set", id=mid)
        if art == "get":
            namen = m.get("params") or []
            name = namen[0] if namen else ""
            wert = self.letzte if name == "results" else self.werte.get(name, "")
            return self._schicke(response="get", id=mid, params={name: wert})
        self._schicke(response=art, id=mid, error_msg="Unbekannte Anfrage")

    def ton(self, daten: bytes) -> None:
        if self.rec is None:
            return
        if self.rate != MODELL_RATE:
            daten, self._vorher = hochrechnen(daten, MODELL_RATE // self.rate, self._vorher)
        if self.rec.AcceptWaveform(daten):
            self.ergebnis(json.loads(self.rec.Result()))

    def ergebnis(self, erg: dict) -> None:
        if not (erg.get("text") or "").strip():
            return
        punkte = bewertung(erg)
        t = treffer(self.ziele, erg.get("text", ""), punkte)
        menue = f"Menü {self.menue}: " if self.menue else ""
        log.info("Sprache: %sWort %s Bewertung %d -> %s", menue, erg.get("text"), punkte, t[0] if t else "-")
        if not t:
            return
        self.letzte = [{"text": t[0], "score": t[1], "grammar": GRAMMATIK, "best": 0}]
        if self.rec is not None:
            self.rec.Reset()
        self._schicke(request="set", id=str(uuid.uuid4()), params={"results": self.letzte})


def modell():
    global _modell
    if _modell is None:
        import vosk
        vosk.SetLogLevel(-1)
        _modell = vosk.Model(MODELL)
    return _modell


async def verbindung(ws) -> None:
    raus: list = []
    s = Sitzung(raus.append)
    try:
        async for nachricht in ws:
            if isinstance(nachricht, bytes):
                await asyncio.to_thread(s.ton, nachricht)
            else:
                await asyncio.to_thread(s.text, nachricht)
            while raus:
                await ws.send(raus.pop(0))
    except Exception as e:                           # Verbindung weg: Asterisk legt eine neue an
        log.debug("Verbindung beendet: %s", e)


async def main() -> None:
    from websockets.asyncio.server import serve
    modell()
    async with serve(verbindung, "0.0.0.0", PORT, subprotocols=["speech_to_text"], ping_interval=None,
                     max_size=2 ** 20):
        log.info("Spracherkennung bereit auf Port %d (Modell %s)", PORT, MODELL)
        await asyncio.Future()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(main())
