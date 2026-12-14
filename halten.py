"""
halten.py - gehaltene Gespräche aus Asterisk, für alle Geräte gleich und ohne Zutun der App

Beim Halten steht sofort der haltende Kanal in held/<nummer> (AstDB), damit *8 das Gespräch holen kann. Erst wenn es
nach WARTEN Sekunden noch gehalten wird, bekommen die anderen Geräte der Nummer die Mitteilung „Übernehmen“. So bleibt
es beim Makeln und kurzen Rückfragen still.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

KANAL = "PJSIP/kamailio-"       # nur Geräte, nicht die Leitungen
WARTEN = 3.0


@dataclass
class Gehalten:
    nummer: str
    kanal: str
    dlg: dict
    faellig: float
    gemeldet: bool = False


def bekannt(wert: str) -> str:
    return "" if wert == "<unknown>" else wert


class Halten:
    def __init__(self, ami, melden: Callable, domain: str, host: str, warten: float = WARTEN,
                 uhr: Callable = time.monotonic):
        self.ami, self.melden, self.domain, self.warten, self.uhr = ami, melden, domain, warten, uhr
        self.kamailio = f"{host}:5064"
        self.lock = threading.RLock()
        self.liste: list[Gehalten] = []             # das zuletzt gehaltene am Ende
        self.geraet: dict[str, str] = {}            # Call-ID -> Gerät, das laut eigener Meldung hält

    # ---------- Ereignisse ----------

    def handle(self, event: dict) -> None:
        art, kanal = event.get("Event"), event.get("Channel", "")
        if not kanal.startswith(KANAL):
            return
        if art == "Hold":
            self._hold(event, kanal)
        elif art in ("Unhold", "Hangup"):
            with self.lock:
                weg = [g for g in self.liste if g.kanal == kanal]
                self.liste = [g for g in self.liste if g.kanal != kanal]
            for g in weg:
                self._speichern(g.nummer)
                self._ende(g)

    def _hold(self, event: dict, kanal: str) -> None:
        if any(g.kanal == kanal for g in self.liste):
            return
        # nach einem Übernehmen mit Replaces lief kein Wählplan, dann steht die Nummer nur als Anrufer im Kanal
        nummer = self.ami.getvar(kanal, "ANLAGE_NR") or event.get("CallerIDNum", "")
        if not bekannt(nummer) or not self.ami.getvar(kanal, "BRIDGEPEER"):
            return
        # Für Replaces erwartet Asterisk im to-tag sein eigenes Tag. Die Apps setzen dort localTag ein.
        dlg = {"call_id": self.ami.getvar(kanal, "CHANNEL(pjsip,call-id)"),
               "local_tag": self.ami.getvar(kanal, "CHANNEL(pjsip,local_tag)"),
               "remote_tag": self.ami.getvar(kanal, "CHANNEL(pjsip,remote_tag)"),
               "remote_uri": f"sip:{bekannt(event.get('ConnectedLineNum', '')) or 'anonymous'}@{self.domain}",
               "remote_name": bekannt(event.get("ConnectedLineName", ""))}
        with self.lock:
            self.liste.append(Gehalten(nummer, kanal, dlg, self.uhr() + self.warten))
        self._speichern(nummer)

    def _speichern(self, nummer: str) -> None:
        kanal = next((g.kanal for g in reversed(self.liste) if g.nummer == nummer), "")
        if kanal:
            self.ami.dbput("held", nummer, kanal)
        else:
            self.ami.dbdel("held", nummer)

    def _ende(self, g: Gehalten) -> None:
        with self.lock:
            device = self.geraet.pop(g.dlg["call_id"], "")
            gemeldet = g.gemeldet
        if gemeldet:
            self.melden("end", g.nummer, {"call_id": g.dlg["call_id"]}, device, exclude=device)

    def verbunden(self) -> None:
        """Nach jeder Verbindung zu Asterisk: Was vorher gehalten wurde, ist unbekannt oder weg"""
        with self.lock:
            weg, self.liste = self.liste, []
        self.ami.dbdeltree("held")
        for g in weg:
            self._ende(g)

    # ---------- Tischtelefone ----------

    def _hinweis(self, g: Gehalten) -> None:
        """SIP-Nachricht: Kamailio gibt sie an die Tischtelefone der Nummer weiter, nicht an die Apps und nicht an das
        Gerät, das laut X-CME-Call selbst hält. Ob ein Telefon sie anzeigt, entscheidet es selbst."""
        nummer = g.dlg["remote_uri"].removeprefix("sip:").partition("@")[0]
        wer = g.dlg["remote_name"] or (nummer if nummer != "anonymous" else "Gespräch")
        self.ami.action("MessageSend", Destination=f"pjsip:kamailio/sip:{g.nummer}@{self.kamailio}",
                        From=f"sip:*8@{self.domain}", Variable=f"X-CME-Call={g.dlg['call_id']}",
                        Body=f"{wer} wird gehalten. *8 zum Übernehmen")

    # ---------- von außen ----------

    def holder(self, call_id: str, device: str, held: bool) -> None:
        """Eine App sagt, dass sie selbst hält: Sie bekommt keine Mitteilung. Kann vor dem Ereignis kommen."""
        with self.lock:
            if held:
                self.geraet.pop(call_id, None)
                self.geraet[call_id] = device
                while len(self.geraet) > 200:       # Meldungen zu Gesprächen, die Asterisk nie gemeldet hat
                    self.geraet.pop(next(iter(self.geraet)))
            elif not any(g.dlg["call_id"] == call_id for g in self.liste):
                self.geraet.pop(call_id, None)

    def faellig(self) -> None:
        """regelmäßig aufrufen: Mitteilungen verschicken, deren Wartezeit um ist"""
        with self.lock:
            dran = [g for g in self.liste if not g.gemeldet and g.faellig <= self.uhr()]
            for g in dran:
                g.gemeldet = True
                device = self.geraet.get(g.dlg["call_id"], "")
                self.melden("held", g.nummer, g.dlg, device, exclude=device)
        for g in dran:
            self._hinweis(g)

    def start(self) -> None:
        def takt():
            while True:
                time.sleep(0.25)
                try:
                    self.faellig()
                except Exception as e:  # noqa: BLE001
                    print(f"Halten: {type(e).__name__}: {e}", flush=True)
        threading.Thread(target=takt, daemon=True, name="halten").start()
        threading.Thread(target=self.ami.run, args=(self.handle, self.verbunden), daemon=True, name="ami-ereignisse").start()
