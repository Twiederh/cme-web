"""Besetztanzeige, Kern: Zustand je Anschluss, Einstellungen, Liste für die Apps.

Reiner Kern ohne Netz und ohne Import aus phoneapp. Quellen (AMI, CME, Kamailio,
Kalender) melden hier ihre Kanäle und Termine, die Apps holen `liste()`.
Zustände: frei, klingelt, spricht, gehalten, termin, unbekannt.
Von Terminen wird nur „bis“ gespeichert, nie Titel, Ort oder Teilnehmer.
"""
import os
import logging
import re
import threading
import time
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

ZUSTAENDE = ("frei", "klingelt", "spricht", "gehalten", "termin", "unbekannt")
GESPRAECHSZUSTAENDE = ("klingelt", "spricht", "gehalten")
# Quellen, die über Gespräche Auskunft geben (kamailio liefert nur Ergänzungen)
GESPRAECHSQUELLEN = ("ami", "cme")
VORRANG = {"spricht": 3, "gehalten": 2, "klingelt": 1}
NUMMERN_TTL = 60.0
log = logging.getLogger("praesenz")


class Gesperrt(Exception):
    """Der Administrator hat „unsichtbar“ für diese Nummer festgelegt."""


def normal(nr: str) -> str:
    """Wie phoneapp.tail: letzte 8 Ziffern, kürzere unverändert."""
    ziffern = re.sub(r"\D", "", str(nr or ""))
    return ziffern[-8:]


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
    except Exception:
        return ZoneInfo("Europe/Berlin")


def _strlist(werte) -> list[str]:
    aus: list[str] = []
    for w in werte or []:
        n = normal(w)
        if n and n not in aus:
            aus.append(n)
    return aus


class Praesenz:
    def __init__(self, db, nummern: Callable[[], list[dict]], geheim, uhr=time.time,
                 heranholen: bool = False):
        self.db = db
        self._nummern_fn = nummern
        self.geheim = geheim
        self.uhr = uhr
        self.heranholen = bool(heranholen)
        self.stand = 0
        self.beobachter: list[Callable[[], None]] = []
        self._lock = threading.RLock()
        self._kanaele: dict[tuple[str, str], tuple[str, str]] = {}
        self._da: set[str] = set()  # Gesprächsquellen, die gerade Auskunft geben
        self._termine: dict[str, dict[str, list[tuple[float, float]]]] = {}
        self._nr_cache: list[dict] = []
        self._nr_zeit: float | None = None
        self._schnappschuss: dict | None = None
        self._schnappschuss = self._aufnahme()

    # ---- Nummern -----------------------------------------------------
    def _nummern(self) -> list[dict]:
        jetzt = self.uhr()
        if self._nr_zeit is None or jetzt - self._nr_zeit >= NUMMERN_TTL:
            try:
                self._nr_cache = [dict(n) for n in (self._nummern_fn() or [])]
                self._nr_zeit = jetzt
            except Exception as e:
                # Zeit nicht setzen: der nächste Aufruf liest erneut
                log.warning("Anschlussliste nicht lesbar (%s), alter Stand bleibt", type(e).__name__)
        return self._nr_cache

    # ---- Dokument ----------------------------------------------------
    def _doc(self) -> dict:
        d = self.db.get("praesenz", {})
        if not isinstance(d, dict):
            d = {}
        d.setdefault("anschluesse", {})
        d.setdefault("admin", {})
        return d

    def _anschluss(self, d: dict, nr: str) -> dict:
        a = d["anschluesse"].setdefault(normal(nr), {})
        a.setdefault("unsichtbar", False)
        a.setdefault("aus", [])
        a.setdefault("reihenfolge", [])
        a.setdefault("kalender", {"schlagworte": [], "quellen": []})
        return a

    def _admin(self, d: dict, nr: str) -> dict:
        return d["admin"].get(normal(nr)) or {}

    # ---- Zustand -----------------------------------------------------
    def _termin_bis(self, n: str, jetzt: float) -> float | None:
        iv = sorted(i for liste in self._termine.get(n, {}).values() for i in liste)
        bis = None
        for von, ende in iv:
            if bis is None:
                if von <= jetzt < ende:
                    bis = ende
            elif von <= bis and ende > bis:
                bis = ende  # nahtlos oder überlappend anschließende Termine
        return bis

    def _zustand(self, nummer: str, doc: dict) -> tuple[str, float | None]:
        n = normal(nummer)
        a = doc["anschluesse"].get(n) or {}
        ad = doc["admin"].get(n) or {}
        if a.get("unsichtbar") or ad.get("unsichtbar_fest"):
            return "unbekannt", None
        bis = self._termin_bis(n, self.uhr())
        if not self._da:
            return ("termin", bis) if bis is not None else ("unbekannt", None)
        best = None
        for (_q, _k), (nr, z) in self._kanaele.items():
            if nr == n and z in VORRANG and (best is None or VORRANG[z] > VORRANG[best]):
                best = z
        if best:
            return best, None
        if bis is not None:
            return "termin", bis
        return "frei", None

    def zustand(self, nummer: str) -> tuple[str, float | None]:
        with self._lock:
            return self._zustand(nummer, self._doc())

    # ---- Änderungen melden -------------------------------------------
    def _aufnahme(self) -> dict:
        doc = self._doc()
        s = {}
        for e in self._nummern():
            n = normal(e.get("number"))
            ad = doc["admin"].get(n) or {}
            s[n] = (e.get("name"), self._zustand(n, doc), bool(ad.get("verborgen")))
        return s

    def _pruefen(self) -> bool:
        """Vergleicht mit dem letzten Stand; True, wenn er sich sichtbar geändert hat."""
        neu = self._aufnahme()
        if neu != self._schnappschuss:
            self._schnappschuss = neu
            self.stand += 1
            return True
        return False

    def _melden(self, geaendert: bool) -> None:
        if geaendert:
            for b in list(self.beobachter):
                try:
                    b()
                except Exception as e:
                    log.warning("Beobachter der Besetztanzeige fehlgeschlagen (%s)", type(e).__name__)

    def tick(self) -> None:
        """Zeit weiterdrehen (Termine enden, Nummern neu lesen); für den Taktgeber."""
        with self._lock:
            g = self._pruefen()
        self._melden(g)

    # ---- Quellen -----------------------------------------------------
    def gespraech(self, quelle: str, nummer: str, kennung: str, zustand: str | None) -> None:
        n = normal(nummer)
        with self._lock:
            if zustand is None:
                self._kanaele.pop((quelle, kennung), None)
            else:
                if zustand not in GESPRAECHSZUSTAENDE:
                    raise ValueError(f"Unbekannter Zustand: {zustand}")
                self._kanaele[(quelle, kennung)] = (n, zustand)
            g = self._pruefen()
        self._melden(g)

    def quelle_status(self, quelle: str, verfuegbar: bool) -> None:
        with self._lock:
            if verfuegbar:
                if quelle in GESPRAECHSQUELLEN:
                    self._da.add(quelle)
            else:
                self._da.discard(quelle)
                for k in [k for k in self._kanaele if k[0] == quelle]:
                    del self._kanaele[k]
            g = self._pruefen()
        self._melden(g)

    def kalender_intervalle(self, nummer: str, quelle_id: str,
                            intervalle: list[tuple[float, float]]) -> None:
        iv = [(float(a), float(b)) for a, b in intervalle if b > a]
        with self._lock:
            self._termine.setdefault(normal(nummer), {})[quelle_id] = iv
            g = self._pruefen()
        self._melden(g)

    def kalender_weg(self, nummer: str, quelle_id: str) -> None:
        with self._lock:
            self._termine.get(normal(nummer), {}).pop(quelle_id, None)
            g = self._pruefen()
        self._melden(g)

    # ---- Einstellungen -----------------------------------------------
    def einstellungen(self, nummer: str) -> dict:
        with self._lock:
            d = self._doc()
            a = self._anschluss(d, nummer)
            fest = bool(self._admin(d, nummer).get("unsichtbar_fest"))
            return {"unsichtbar": bool(a["unsichtbar"]) or fest, "unsichtbar_fest": fest,
                    "aus": list(a["aus"]), "reihenfolge": list(a["reihenfolge"]),
                    "kalender": a["kalender"]}

    def setze_unsichtbar(self, nummer: str, an: bool) -> None:
        with self._lock:
            d = self._doc()
            if not an and self._admin(d, nummer).get("unsichtbar_fest"):
                raise Gesperrt("Unsichtbar ist vom Administrator festgelegt.")
            self._anschluss(d, nummer)["unsichtbar"] = bool(an)
            self.db.put("praesenz", d)
            g = self._pruefen()
        self._melden(g)

    def setze_auswahl(self, nummer: str, aus: list[str], reihenfolge: list[str]) -> None:
        with self._lock:
            d = self._doc()
            a = self._anschluss(d, nummer)
            a["aus"] = _strlist(aus)
            a["reihenfolge"] = _strlist(reihenfolge)
            self.db.put("praesenz", d)
            g = self._pruefen()
        self._melden(g)

    def admin(self) -> list[dict]:
        with self._lock:
            d = self._doc()
            out = []
            for e in self._nummern():
                ad = self._admin(d, e.get("number"))
                out.append({"nummer": e.get("number"), "name": e.get("name"),
                            "verborgen": bool(ad.get("verborgen")),
                            "unsichtbar_fest": bool(ad.get("unsichtbar_fest"))})
            return out

    def setze_admin(self, nummer: str, verborgen: bool, unsichtbar_fest: bool) -> None:
        with self._lock:
            d = self._doc()
            n = normal(nummer)
            if verborgen or unsichtbar_fest:
                d["admin"][n] = {"verborgen": bool(verborgen),
                                 "unsichtbar_fest": bool(unsichtbar_fest)}
            else:
                d["admin"].pop(n, None)
            self.db.put("praesenz", d)
            g = self._pruefen()
        self._melden(g)

    # ---- Liste -------------------------------------------------------
    def liste(self, ext: str) -> dict:
        eigen = normal(ext)
        with self._lock:
            g = self._pruefen()  # Zeit und Nummern nachziehen
            d = self._doc()
            a = d["anschluesse"].get(eigen) or {}
            fest = bool(self._admin(d, eigen).get("unsichtbar_fest"))
            aus = set(_strlist(a.get("aus")))
            reihenfolge = _strlist(a.get("reihenfolge"))
            eintraege = {}
            for e in self._nummern():
                n = normal(e.get("number"))
                if not n or n == eigen or self._admin(d, n).get("verborgen"):
                    continue
                eintraege.setdefault(n, e)
            ordnung = [n for n in reihenfolge if n in eintraege]
            rest = sorted((n for n in eintraege if n not in ordnung),
                          key=lambda n: (len(str(eintraege[n].get("number"))),
                                         str(eintraege[n].get("number"))))
            kollegen = []
            for n in ordnung + rest:
                e = eintraege[n]
                z, bis = self._zustand(n, d)
                k = {"nummer": e.get("number"), "name": e.get("name"), "zustand": z,
                     "ausgeblendet": n in aus}
                if z == "termin" and bis is not None:
                    k["bis"] = datetime.fromtimestamp(bis, _tz()).strftime("%H:%M")
                kollegen.append(k)
            r = {"ok": True, "stand": self.stand, "heranholen": self.heranholen,
                 "unsichtbar": bool(a.get("unsichtbar")) or fest, "unsichtbar_fest": fest,
                 "kollegen": kollegen}
        self._melden(g)
        return r
