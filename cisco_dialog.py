"""
cisco_dialog.py - Leitungsanzeige der Cisco-Telefone ohne CME (dialog-Abos, NOTIFYs im Format der CME)

Kamailio gibt `SUBSCRIBE Event: dialog` der Tischtelefone an den SIP-Teil von cme-web (sharedline.Agent, Port 5074),
mit `X-CME-Geraet` (geprüfter Anmeldename) und Record-Route. `Abos` beantwortet sie und baut die NOTIFYs; senden tut
sharedline.Agent. `Quelle` hört am AMI-Strom (anlage_asterisk.Mithoerer) mit und meldet jedes Gespräch eines Geräts
(Kanal Asterisk ↔ Kamailio) an `Abos.aendern`. Jedes Gerät einer Nummer sieht die Gespräche der anderen Geräte:
`confirmed`, gehalten mit `<param pname="+sip.rendering" pval="no"/>`, Ende `terminated`. `early` nie: auf einer
Nummer klingeln alle Geräte selbst.

Ohne die Cisco-Erweiterung (Namensraum mit Ciscos Tippfehler „parmams“) zeigt das 8845 nichts an. Die Tags sind so
gesetzt, dass „Forts.“ `Replaces: <call-id>;to-tag=<local-tag>;from-tag=<remote-tag>` schickt: local-tag ist das Tag
von Asterisk, remote-tag das des Geräts (wie bei den Apps).

Gerät eines Gesprächs: bei Anrufen vom Gerät aus GERAET (Wählplan) bzw. X-CME-Geraet (Forts. ohne Wählplan). Bei
Anrufen an die Nummer weiß Asterisk nicht, welches Gerät angenommen hat; dann bekommen alle Abos der Nummer das Gespräch.
Protokoll: nur Gerät, Nummer und Anzahl, nie Namen der Gegenseite.
"""

from __future__ import annotations

import random
import re
import string
import threading
import time
from dataclasses import dataclass
from typing import Callable
from xml.sax.saxutils import escape, quoteattr

from praesenz import normal

CISCO_NS = "urn:x-cisco:parmams:xml:ns:dialog-info:dialog:callinfo-dialog"
KANAL = "PJSIP/kamailio-"       # Geräte (Tischtelefone und Apps), nicht die Leitungen
EXPIRES_MAX = 7200
EXPIRES_STANDARD = 3600
VERLOREN = "CMEVerbindungVerloren"


@dataclass
class Gespraech:
    nummer: str
    geraet: str             # Anmeldename des Geräts, "" = unbekannt
    call_id: str
    local_tag: str          # Tag von Asterisk
    remote_tag: str         # Tag des Geräts
    gegen_nr: str
    gegen_name: str
    gehalten: bool = False


def _rnd(n: int = 10) -> str:
    return "".join(random.choice(string.ascii_letters + string.digits) for _ in range(n))


def _header(msg: str, name: str) -> str:
    m = re.search(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)
    return m.group(1).strip() if m else ""


def _headers(msg: str, name: str) -> list[str]:
    kopf = msg.split("\r\n\r\n", 1)[0]
    return [m.group(1).strip() for m in re.finditer(rf"^{name}\s*:\s*(.*)$", kopf, re.I | re.M)]


def _tag(h: str) -> str:
    m = re.search(r";\s*tag=([^;>\s]+)", h)
    return m.group(1) if m else ""


def _uri(h: str) -> str:
    m = re.search(r"<([^>]+)>", h)
    return m.group(1) if m else h.split(";", 1)[0].strip()


def _hostport(uri: str) -> tuple[str, int] | None:
    m = re.match(r"sips?:(?:[^@;>]+@)?(\[[^\]]+\]|[^:;>]+)(?::(\d+))?", uri)
    return (m.group(1), int(m.group(2) or 5060)) if m else None


def ziel(msg: str, addr) -> tuple[str, int]:
    """Wohin die NOTIFYs eines Abos gehen: oberste Record-Route, sonst Contact (Kamailio), sonst der Absender."""
    rr = _headers(msg, "Record-Route")
    for kandidat in ([rr[0].split(",")[0]] if rr else []) + [_header(msg, "Contact")]:
        hp = _hostport(_uri(kandidat)) if kandidat else None
        if hp:
            return hp
    return tuple(addr)


def _dialog(g: Gespraech, nummer: str, domain: str, zustand: str) -> str:
    rend = '<param pname="+sip.rendering" pval="no"/>' if g.gehalten and zustand == "confirmed" else ""
    nr = g.gegen_nr if re.fullmatch(r"[\w.+*#-]+", g.gegen_nr or "") else "anonymous"
    anzeige = g.gegen_name or (g.gegen_nr if nr != "anonymous" else "")
    return (f'<dialog id={quoteattr(g.call_id)} call-id={quoteattr(g.call_id)} local-tag={quoteattr(g.local_tag)} '
            f'remote-tag={quoteattr(g.remote_tag)} direction="recipient"><state>{zustand}</state>'
            f'<call:instance>1</call:instance><call:orientation>From</call:orientation><call:lock>unlocked</call:lock>'
            f'<local><identity display={quoteattr(nummer)}>sip:{escape(nummer)}@{escape(domain)}</identity>'
            f'<target uri={quoteattr(f"sip:{nummer}@{domain}")}>{rend}</target></local>'
            f'<remote><identity display={quoteattr(anzeige)}>sip:{escape(nr)}@{escape(domain)}</identity></remote>'
            f'</dialog>')


def notify_body(nummer: str, domain: str, version: int, gespraeche: list[Gespraech], ende: list[Gespraech],
                voll: bool) -> str:
    """Inhalt eines dialog-NOTIFY wie von der CME (Cisco-Erweiterung call:instance/orientation/lock)."""
    teile = [_dialog(g, nummer, domain, "confirmed") for g in gespraeche]
    teile += [_dialog(g, nummer, domain, "terminated") for g in ende]
    return ('<?xml version="1.0" encoding="UTF-8"?><dialog-info xmlns="urn:ietf:params:xml:ns:dialog-info" '
            f'xmlns:call="{CISCO_NS}" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:schemaLocation="urn:ietf:params:xml:ns:dialog-info" '
            f'version="{int(version)}" notify-state="{"full" if voll else "partial"}" '
            f'entity={quoteattr(f"sip:{nummer}@{domain}")}>{"".join(teile)}</dialog-info>')


@dataclass
class Abo:
    geraet: str
    nummer: str             # wie im To des SUBSCRIBE
    call_id: str
    von: str                # From des SUBSCRIBE (mit Tag) = To der NOTIFYs
    an: str                 # To des SUBSCRIBE mit unserem Tag = From der NOTIFYs
    ruri: str               # Contact des Geräts (bei topos: Kamailio)
    route: list[str]
    ziel: tuple[str, int]
    ablauf: float
    cseq: int = 0
    version: int = 0

    @property
    def schluessel(self) -> tuple[str, str, str]:
        return self.call_id, _tag(self.von), _tag(self.an)


class Abos:
    def __init__(self, nummer_von: Callable[[str], str], host: str, port: int, domain: str,
                 uhr: Callable[[], float] = time.time):
        self.nummer_von, self.host, self.port, self.domain, self.uhr = nummer_von, host, port, domain, uhr
        self.lock = threading.RLock()
        self.abos: dict[tuple[str, str, str], Abo] = {}
        self.gespraeche: dict[tuple[str, str], Gespraech] = {}   # (Call-ID, local-tag) -> Gespräch

    # ---------- SIP ----------

    def _antwort(self, req: str, status: str, to_tag: str = "", extra: list[str] | None = None) -> str:
        kopf = req.split("\r\n\r\n", 1)[0].split("\r\n")
        via = [z for z in kopf if re.match(r"(Via|v)\s*:", z, re.I)]
        rr = [z for z in kopf if re.match(r"Record-Route\s*:", z, re.I)] if status.startswith("2") else []
        to = _header(req, "To")
        if not _tag(to):
            to += f";tag={to_tag or _rnd(8)}"
        zeilen = [f"SIP/2.0 {status}"] + via + rr + [
            f"From: {_header(req, 'From')}", f"To: {to}", f"Call-ID: {_header(req, 'Call-ID')}",
            f"CSeq: {_header(req, 'CSeq')}"] + (extra or []) + ["Content-Length: 0", "", ""]
        return "\r\n".join(zeilen)

    def _notify(self, abo: Abo, inhalt: str, zustand: str) -> str:
        abo.cseq += 1
        zeilen = [f"NOTIFY {abo.ruri} SIP/2.0",
                  f"Via: SIP/2.0/UDP {self.host}:{self.port};branch=z9hG4bK{_rnd(12)};rport"]
        zeilen += [f"Route: {r}" for r in abo.route]
        zeilen += [f"From: {abo.an}", f"To: {abo.von}", f"Call-ID: {abo.call_id}", f"CSeq: {abo.cseq} NOTIFY",
                   "Max-Forwards: 70", "Event: dialog", f"Subscription-State: {zustand}",
                   f"Contact: <sip:cme-web@{self.host}:{self.port}>",
                   "Content-Type: application/dialog-info+xml", f"Content-Length: {len(inhalt.encode())}", "", inhalt]
        return "\r\n".join(zeilen)

    def _body(self, abo: Abo, gespraeche: list[Gespraech], ende: list[Gespraech], voll: bool) -> str:
        abo.version += 1
        return notify_body(abo.nummer, self.domain, abo.version, gespraeche, ende, voll)

    def _aktiv(self, abo: Abo) -> str:
        return f"active;expires={max(0, int(abo.ablauf - self.uhr()))}"

    def _fremd(self, abo: Abo, g: Gespraech) -> bool:
        """Gespräch eines anderen Geräts derselben Nummer (unbekanntes Gerät: für alle)"""
        return normal(g.nummer) == normal(abo.nummer) and (not g.geraet or g.geraet.lower() != abo.geraet.lower())

    def _voll(self, abo: Abo) -> str:
        liste = [g for g in self.gespraeche.values() if self._fremd(abo, g)]
        return self._notify(abo, self._body(abo, liste, [], True), self._aktiv(abo))

    def subscribe(self, msg: str, addr) -> tuple[str, list[str]]:
        """SUBSCRIBE Event: dialog -> (Antwort, NOTIFYs an ziel(msg, addr))"""
        try:
            expires = int(_header(msg, "Expires") or EXPIRES_STANDARD)
        except ValueError:
            expires = EXPIRES_STANDARD
        expires = max(0, min(expires, EXPIRES_MAX))
        to_tag = _tag(_header(msg, "To"))
        with self.lock:
            if to_tag:                                   # Auffrischen oder Beenden im Abo-Dialog
                abo = self.abos.get((_header(msg, "Call-ID"), _tag(_header(msg, "From")), to_tag))
                if abo is None or abo.ablauf <= self.uhr():
                    if abo:
                        self.abos.pop(abo.schluessel, None)
                    return self._antwort(msg, "481 Call/Transaction Does Not Exist"), []
                return self._annehmen(msg, abo, expires)
            geraet = re.sub(r"[^A-Za-z0-9]", "", _header(msg, "X-CME-Geraet"))
            m = re.search(r"sips?:([^@;>]+)@", _header(msg, "To"))
            nummer = m.group(1) if m else ""
            soll = str(self.nummer_von(geraet) or "").strip() if geraet else ""
            if not geraet or not nummer or not soll or normal(soll) != normal(nummer) or not _tag(_header(msg, "From")):
                print(f"Leitungsanzeige: dialog-Abo von {geraet or '?'} für {nummer or '?'} abgelehnt", flush=True)
                return self._antwort(msg, "403 Forbidden"), []
            abo = Abo(geraet, nummer, _header(msg, "Call-ID"), _header(msg, "From"),
                      f"{_header(msg, 'To')};tag={_rnd(10)}", _uri(_header(msg, "Contact")) or f"sip:{nummer}@{self.domain}",
                      [r.strip() for h in _headers(msg, "Record-Route") for r in h.split(",") if r.strip()],
                      ziel(msg, addr), 0.0)
            # ein neues Abo desselben Geräts ersetzt das alte (Neustart des Telefons)
            for k in [k for k, a in self.abos.items() if a.geraet.lower() == geraet.lower() and a.nummer == nummer]:
                del self.abos[k]
            if expires:
                print(f"Leitungsanzeige: {geraet} abonniert {nummer}", flush=True)
            return self._annehmen(msg, abo, expires)

    def _annehmen(self, msg: str, abo: Abo, expires: int) -> tuple[str, list[str]]:
        abo.ablauf = self.uhr() + expires
        antwort = self._antwort(msg, "200 OK", _tag(abo.an),
                                [f"Contact: <sip:cme-web@{self.host}:{self.port}>", f"Expires: {expires}"])
        if not expires:
            self.abos.pop(abo.schluessel, None)
            return antwort, [self._notify(abo, self._body(abo, [], [], True), "terminated;reason=timeout")]
        self.abos[abo.schluessel] = abo
        return antwort, [self._voll(abo)]

    # ---------- Gespräche ----------

    def aendern(self, g: Gespraech | None, ende: Gespraech | None) -> list[tuple[tuple[str, int], str]]:
        """Gespräch neu/geändert (g) oder beendet (ende) -> NOTIFYs (Adresse, Text) an die anderen Geräte der Nummer"""
        raus = []
        with self.lock:
            if g is not None:
                self.gespraeche[(g.call_id, g.local_tag)] = g
            if ende is not None and self.gespraeche.pop((ende.call_id, ende.local_tag), None) is None:
                ende = None
            jetzt = self.uhr()
            for abo in list(self.abos.values()):
                neu = [g] if g is not None and self._fremd(abo, g) else []
                weg = [ende] if ende is not None and self._fremd(abo, ende) else []
                if (neu or weg) and abo.ablauf > jetzt:
                    raus.append((abo.ziel, self._notify(abo, self._body(abo, neu, weg, False), self._aktiv(abo))))
        return raus

    def alle_beenden(self) -> list[tuple[tuple[str, int], str]]:
        """Alle bekannten Gespräche enden (Verbindung zu Asterisk weg)"""
        raus = []
        with self.lock:
            for g in list(self.gespraeche.values()):
                raus += self.aendern(None, g)
        return raus

    # ---------- Verwaltung ----------

    def abgelaufen(self, jetzt: float) -> list[tuple[tuple[str, int], str]]:
        """Abgelaufene Abos und Abos, deren Gerät nicht mehr zur Nummer gehört, mit terminated beenden"""
        raus = []
        with self.lock:
            for k, abo in list(self.abos.items()):
                grund = "timeout" if abo.ablauf <= jetzt else ""
                if not grund:
                    try:
                        soll = str(self.nummer_von(abo.geraet) or "").strip()
                    except Exception:  # noqa: BLE001   Geräteliste nicht lesbar: Abo bleibt
                        soll = abo.nummer
                    if not soll or normal(soll) != normal(abo.nummer):
                        grund = "deactivated"
                if grund:
                    del self.abos[k]
                    print(f"Leitungsanzeige: Abo von {abo.geraet} auf {abo.nummer} beendet ({grund})", flush=True)
                    raus.append((abo.ziel, self._notify(abo, self._body(abo, [], [], True),
                                                        f"terminated;reason={grund}")))
        return raus

    def weg(self, call_id: str) -> None:
        """Das Gerät kennt das Abo nicht mehr (481 auf ein NOTIFY)"""
        with self.lock:
            for k in [k for k in self.abos if k[0] == call_id]:
                del self.abos[k]

    def hat_abo(self, geraet: str) -> bool:
        """Hat das Gerät gerade ein gültiges dialog-Abo?"""
        jetzt = self.uhr()
        with self.lock:
            return any(a.geraet.lower() == (geraet or "").lower() and a.ablauf > jetzt for a in self.abos.values())


def _bekannt(wert: str) -> str:
    return "" if wert in ("<unknown>", None) else wert


class Quelle:
    """Gespräche der Geräte aus dem AMI-Strom (wie halten.py/praesenz_ami.py) -> Abos.aendern -> senden"""

    def __init__(self, abos: Abos, ami, senden: Callable[[list], None]):
        self.abos, self.ami, self.senden = abos, ami, senden
        self.lock = threading.RLock()
        self.nummer: dict[str, str] = {}             # Uniqueid -> Nummer aus UserEvent AnlageNr
        self.laufend: dict[str, Gespraech] = {}      # Uniqueid -> gemeldetes Gespräch
        self.bestand: list[dict] | None = None
        self.weg: set[str] = set()                   # seit alle() aufgelegt
        self.gen = 0
        self._faden: threading.Thread | None = None

    def _raus(self, liste: list) -> None:
        if liste:
            try:
                self.senden(liste)
            except Exception as e:  # noqa: BLE001
                print(f"Leitungsanzeige: Senden gescheitert ({type(e).__name__})", flush=True)

    def _gespraech(self, uid: str, kanal: str, event: dict, gehalten: bool) -> Gespraech | None:
        """Angaben zum Kanal über AMI (blockiert kurz, wie halten.py)"""
        dialplan = uid in self.nummer
        nummer = self.nummer.get(uid) or self.ami.getvar(kanal, "ANLAGE_NR") or _bekannt(event.get("CallerIDNum", ""))
        if not nummer:
            return None
        geraet = self.ami.getvar(kanal, "GERAET")
        if not geraet and not dialplan and not self.ami.getvar(kanal, "ANLAGE_NR"):
            geraet = self.ami.getvar(kanal, "PJSIP_HEADER(read,X-CME-Geraet)")     # Forts. ohne Wählplan
        call_id = self.ami.getvar(kanal, "CHANNEL(pjsip,call-id)")
        if not call_id:
            return None
        return Gespraech(nummer.strip(), re.sub(r"[^A-Za-z0-9]", "", geraet), call_id,
                         self.ami.getvar(kanal, "CHANNEL(pjsip,local_tag)"),
                         self.ami.getvar(kanal, "CHANNEL(pjsip,remote_tag)"),
                         _bekannt(event.get("ConnectedLineNum", "")), _bekannt(event.get("ConnectedLineName", "")),
                         gehalten)

    def _setzen(self, uid: str, g: Gespraech) -> None:
        with self.lock:
            if uid in self.weg:
                return
            alt = self.laufend.get(uid)
            if alt == g:
                return
            self.laufend[uid] = g
            raus = self.abos.aendern(g, None)
        self._raus(raus)

    def handle(self, event: dict) -> None:
        art, uid, kanal = event.get("Event"), event.get("Uniqueid", ""), event.get("Channel", "")
        if art == VERLOREN:
            with self.lock:
                self.gen += 1
                self.bestand, self.nummer = None, {}
                self.laufend.clear()
                raus = self.abos.alle_beenden()
            self._raus(raus)
            return
        if art == "CoreShowChannel":
            with self.lock:
                if self.bestand is not None:
                    self.bestand.append(dict(event))
            return
        if art == "CoreShowChannelsComplete":
            with self.lock:
                liste, gen, self.bestand = self.bestand, self.gen, None
            if liste is not None:     # getvar blockiert; der Ereignis-Thread darf dafür nicht warten
                self._faden = threading.Thread(target=self._bestand, args=(liste, gen), daemon=True,
                                               name="leitungsanzeige-bestand")
                self._faden.start()
            return
        if not uid or not kanal.startswith(KANAL):
            return
        if art == "UserEvent" and event.get("UserEvent") == "AnlageNr":
            if event.get("Nummer"):
                self.nummer[uid] = event["Nummer"].strip()
        elif art == "Newstate" and event.get("ChannelState") == "6":
            # nur verbunden; Newchannel im Zustand 4 (Anrufer) und Klingeln (5) nie: early wird nicht gemeldet
            if uid not in self.laufend and (g := self._gespraech(uid, kanal, event, False)):
                self._setzen(uid, g)
        elif art in ("Hold", "Unhold"):
            alt = self.laufend.get(uid)
            g = Gespraech(**{**alt.__dict__, "gehalten": art == "Hold"}) if alt \
                else self._gespraech(uid, kanal, event, art == "Hold")
            if g:
                self._setzen(uid, g)
        elif art == "BridgeEnter" and uid in self.laufend:
            alt = self.laufend[uid]
            nr, name = _bekannt(event.get("ConnectedLineNum", "")), _bekannt(event.get("ConnectedLineName", ""))
            if (nr or name) and (nr, name) != (alt.gegen_nr, alt.gegen_name):
                self._setzen(uid, Gespraech(**{**alt.__dict__, "gegen_nr": nr, "gegen_name": name}))
        elif art == "Hangup":
            with self.lock:
                self.nummer.pop(uid, None)
                alt = self.laufend.pop(uid, None)
                if self.bestand is not None or (self._faden and self._faden.is_alive()):
                    self.weg.add(uid)
                raus = self.abos.aendern(None, alt) if alt else []
            self._raus(raus)

    # ---------- Bestand ----------

    def alle(self) -> None:
        """Nach jeder Verbindung zu Asterisk: Bekanntes beenden, dann den Bestand holen (gehalten erst wieder mit dem
        nächsten Hold-Ereignis: bis dahin confirmed, nie frei)."""
        with self.lock:
            self.gen += 1
            self.bestand, self.weg = [], set()
            self.laufend.clear()
            raus = self.abos.alle_beenden()
        self._raus(raus)
        try:
            r = self.ami.action("CoreShowChannels")
        except Exception as e:  # noqa: BLE001
            print(f"Leitungsanzeige: Bestand nicht abrufbar ({type(e).__name__})", flush=True)
            r = {}
        if r.get("Response") != "Success":
            with self.lock:
                self.bestand = None

    def _bestand(self, liste: list[dict], gen: int) -> None:
        try:
            for e in liste:
                uid, kanal = e.get("Uniqueid", ""), e.get("Channel", "")
                if not uid or not kanal.startswith(KANAL) or e.get("ChannelState") != "6":
                    continue
                with self.lock:
                    if gen != self.gen or uid in self.weg or uid in self.laufend:
                        continue
                g = self._gespraech(uid, kanal, e, False)
                if g:
                    with self.lock:
                        if gen == self.gen:
                            self._setzen(uid, g)
        except Exception as ex:  # noqa: BLE001
            print(f"Leitungsanzeige: Bestand nicht übernommen ({type(ex).__name__})", flush=True)

    def warten(self, sek: float = 5.0) -> None:
        """Für Tests: auf die Übernahme des Bestands warten"""
        f = self._faden
        if f:
            f.join(sek)
