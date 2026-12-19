"""Besetztanzeige: ICS-Kalender zu Belegt-Intervallen (reine Auswertung, ohne Netz).

Titel, Ort und Teilnehmer werden nur im Speicher dieser Funktionen gelesen und
nie zurückgegeben, gespeichert oder protokolliert."""
import os
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo


class KalenderFehler(Exception):
    """ICS nicht lesbar."""


def _zone():
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
    except Exception:
        return ZoneInfo("Europe/Berlin")


def _epoch(dt, zone):
    """Epoch aus datetime; ohne Zeitzone (floating) gilt die Ortszeit. Datum (ganztägig): None."""
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=zone)
        return dt.timestamp()
    return None


def _mails(wert):
    if wert is None:
        return []
    if not isinstance(wert, list):
        wert = [wert]
    return wert


def _abgelehnt(ev, eigene):
    if not eigene:
        return False
    for a in _mails(ev.get("ATTENDEE")):
        params = getattr(a, "params", {}) or {}
        if str(params.get("PARTSTAT", "")).upper() != "DECLINED":
            continue
        adr = a.strip()
        if adr.lower().startswith("mailto:"):
            adr = adr[7:]
        if adr.lower() in eigene:
            return True
    return False


def _zaehlt(ev, schlagworte, eigene):
    if str(ev.get("STATUS", "")).upper() == "CANCELLED":
        return False
    if str(ev.get("TRANSP", "")).upper() == "TRANSPARENT":
        return False
    if _abgelehnt(ev, eigene):
        return False
    if schlagworte:
        titel = str(ev.get("SUMMARY", "")).lower()
        if not any(s.lower() in titel for s in schlagworte if s):
            return False
    return True


def _zusammenfassen(paare):
    out = []
    for a, b in sorted(paare):
        if out and a <= out[-1][1]:
            if b > out[-1][1]:
                out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def intervalle(ics, schlagworte, eigene, von, bis):
    """Zählende Termine im Fenster [von, bis] als Epoch-Paare, sortiert, zusammengefasst.
    `eigene`: kleingeschriebene E-Mail-Adressen (für PARTSTAT=DECLINED)."""
    import icalendar
    import recurring_ical_events
    zone = _zone()
    eigene = {e.lower() for e in (eigene or ())}
    try:
        cal = icalendar.Calendar.from_ical(ics)
        if not getattr(cal, "name", "") == "VCALENDAR":
            raise ValueError("kein VCALENDAR")
        events = recurring_ical_events.of(cal).between(
            datetime.fromtimestamp(von, timezone.utc), datetime.fromtimestamp(bis, timezone.utc))
    except Exception as e:
        raise KalenderFehler("Kalender nicht lesbar (%s)" % type(e).__name__) from None
    paare = []
    for ev in events:
        try:
            if not _zaehlt(ev, schlagworte, eigene):
                continue
            ds = ev.get("DTSTART")
            if ds is None:
                continue
            a = _epoch(ds.dt, zone)
            if a is None:  # ganztägig
                continue
            if ev.get("DTEND") is not None:
                b = _epoch(ev["DTEND"].dt, zone)
            elif ev.get("DURATION") is not None:
                b = a + ev["DURATION"].dt.total_seconds()
            else:
                b = a
            if b is None or b <= a:
                continue
            paare.append((a, b))
        except Exception:
            continue
    return _zusammenfassen(paare)


_BEHALTEN = ("UID", "DTSTART", "DTEND", "DURATION", "RRULE", "RDATE", "EXDATE", "EXRULE",
             "RECURRENCE-ID", "SEQUENCE")


def importieren(ics, schlagworte, eigene, jetzt):
    """Hochgeladene ICS-Datei auf das Nötige kürzen: (ICS-Text, Anzahl zählender Termine).
    Es bleiben nur Zeiten, Wiederholungen und Kennungen; Titel, Ort, Teilnehmer und Anhänge fallen weg.
    Schlagworte und abgesagte Einladungen werden deshalb schon hier ausgewertet."""
    import icalendar
    eigene = {e.lower() for e in (eigene or ())}
    zone = _zone()
    if len(ics) > MAX_BYTES:
        raise KalenderFehler("Kalender zu groß")
    try:
        cal = icalendar.Calendar.from_ical(ics)
        if getattr(cal, "name", "") != "VCALENDAR":
            raise ValueError("kein VCALENDAR")
    except Exception:
        raise KalenderFehler("Die Datei ist kein lesbarer Kalender (.ics).") from None
    neu = icalendar.Calendar()
    neu.add("VERSION", "2.0")
    neu.add("PRODID", "-//cme-web//Besetztanzeige//DE")
    if cal.get("X-WR-TIMEZONE") is not None:
        neu["X-WR-TIMEZONE"] = cal["X-WR-TIMEZONE"]
    anzahl = 0
    for teil in cal.subcomponents:
        if teil.name == "VTIMEZONE":
            neu.add_component(teil)
        if teil.name != "VEVENT" or teil.get("DTSTART") is None:
            continue
        try:
            zaehlt = _zaehlt(teil, schlagworte, eigene)
            serie = any(teil.get(k) is not None for k in ("RRULE", "RDATE", "RECURRENCE-ID"))
            if not serie:
                a = _epoch(teil["DTSTART"].dt, zone)
                if a is None or not zaehlt:  # ganztägig oder zählt nicht
                    continue
                if teil.get("DTEND") is not None:
                    b = _epoch(teil["DTEND"].dt, zone)
                elif teil.get("DURATION") is not None:
                    b = a + teil["DURATION"].dt.total_seconds()
                else:
                    b = a
                if b is None or b < jetzt - 86400:
                    continue
        except Exception:
            continue
        ev = icalendar.Event()
        for k in _BEHALTEN:
            if teil.get(k) is not None:
                ev[k] = teil[k]
        if not zaehlt:  # bleibt als Ausnahme einer Serie stehen, sonst gälte wieder der ursprüngliche Termin
            ev.add("TRANSP", "TRANSPARENT")
        else:
            anzahl += 1
        neu.add_component(ev)
    return neu.to_ical().decode("utf-8"), anzahl


def termin_bis(intervalle_, jetzt):
    """Ende des zusammenhängenden Termins, in dem `jetzt` liegt (Ende exklusiv), sonst None."""
    for a, b in _zusammenfassen(intervalle_):
        if a <= jetzt < b:
            return b
    return None


# ---- Abruf (ICS per GET, CalDAV per REPORT) ---------------------------------
ABRUF_ZEITLIMIT = 15
MAX_BYTES = 20 * 1024 * 1024
_uhr = time.monotonic  # Tests ersetzen die Uhr
_REPORT = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    '<d:prop><c:calendar-data/></d:prop>'
    '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
    '<c:time-range start="%s" end="%s"/>'
    '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')


def _utc(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _pruefe_status(r):
    code = getattr(r, "status_code", 0)
    if code in (401, 403):
        raise KalenderFehler("Anmeldung abgelehnt (%d)" % code)
    if code == 404:
        raise KalenderFehler("Nicht gefunden (404)")
    if not 200 <= code < 300:
        raise KalenderFehler("Fehler %s" % code)


def _lesen(r, ende):
    """Body mit Gesamtfrist und Größengrenze lesen (stream), Antwort danach schließen."""
    try:
        if not hasattr(r, "iter_content"):
            teile = [r.content or b""]
            if len(teile[0]) > MAX_BYTES:
                raise KalenderFehler("Kalender zu groß")
            return teile[0]
        teile, gesamt = [], 0
        for stueck in r.iter_content(chunk_size=65536):
            if _uhr() > ende:
                raise KalenderFehler("Zeitüberschreitung")
            gesamt += len(stueck)
            if gesamt > MAX_BYTES:
                raise KalenderFehler("Kalender zu groß")
            teile.append(stueck)
        if _uhr() > ende:
            raise KalenderFehler("Zeitüberschreitung")
        return b"".join(teile)
    finally:
        close = getattr(r, "close", None)
        if close:
            close()


def _caldav_zusammen(xml_bytes):
    """Alle calendar-data eines multistatus zu einem VCALENDAR."""
    import re
    import xml.etree.ElementTree as ET
    try:
        wurzel = ET.fromstring(xml_bytes)
    except ET.ParseError:
        raise KalenderFehler("Kein Kalender") from None
    if not wurzel.tag.lower().endswith("multistatus"):
        raise KalenderFehler("Kein Kalender")
    teile, gesehen = [], set()
    for el in wurzel.iter():
        if not el.tag.endswith("}calendar-data") or not (el.text or "").strip():
            continue
        text = el.text.replace("\r\n", "\n")
        m = re.search(r"BEGIN:VCALENDAR\n(.*)END:VCALENDAR", text, re.S)
        if not m:
            continue
        inner = re.sub(r"^(VERSION|PRODID|CALSCALE|METHOD):.*\n", "", m.group(1), flags=re.M)
        # gleiche Zeitzonendefinitionen nur einmal
        for tz in re.findall(r"BEGIN:VTIMEZONE\n.*?END:VTIMEZONE\n", inner, re.S):
            if tz in gesehen:
                inner = inner.replace(tz, "", 1)
            else:
                gesehen.add(tz)
        teile.append(inner)
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//cme-web//Besetztanzeige//DE\r\n"
            + "".join(teile) + "END:VCALENDAR\r\n").replace("\n", "\r\n").replace("\r\r\n", "\r\n").encode()


class _Waechter:
    """Bricht den Abruf nach der Gesamtfrist von außen ab: schließt alle Sockets der Sitzung,
    das blockierende Lesen kehrt dann mit Fehler zurück."""

    def __init__(self, frist):
        import threading
        self.abgelaufen = threading.Event()
        self.socks = []
        self._timer = threading.Timer(frist, self._abbruch)
        self._timer.daemon = True

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.cancel()

    def _abbruch(self):
        import socket
        self.abgelaufen.set()
        for s in list(self.socks):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _sitzung(waechter, verify=True):
    """Eigene requests-Sitzung, deren Verbindungen der Wächter kennt."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    def merke(basis):
        class C(basis):
            def _new_conn(self):
                sock = super()._new_conn()  # roher Socket: deckt den Handshake ab
                waechter.socks.append(sock)
                if waechter.abgelaufen.is_set():
                    waechter._abbruch()
                return sock

            def connect(self):
                super().connect()
                # TLS-Socket: der rohe Socket ist danach abgelöst (fileno -1)
                if self.sock is not None:
                    waechter.socks.append(self.sock)
                    if waechter.abgelaufen.is_set():
                        waechter._abbruch()
        return C

    class PH(HTTPConnectionPool):
        ConnectionCls = merke(HTTPConnection)

    class PS(HTTPSConnectionPool):
        ConnectionCls = merke(HTTPSConnection)

    klassen = {"http": PH, "https": PS}

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            super().init_poolmanager(*a, **kw)
            self.poolmanager.pool_classes_by_scheme = dict(klassen)

        def proxy_manager_for(self, proxy, **kw):
            m = super().proxy_manager_for(proxy, **kw)
            m.pool_classes_by_scheme = dict(klassen)
            return m

    sess = requests.Session()
    sess.verify = verify
    sess.mount("http://", Adapter())
    sess.mount("https://", Adapter())
    return sess


MAX_UMLEITUNGEN = 3


def _schemata():
    return ("https", "http") if os.environ.get("KALENDER_HTTP_ERLAUBT") == "1" else ("https",)


def _anfrage(http, methode, url, ende, **kw):
    """Eine Anfrage, Umleitungen von Hand: jede Station mit derselben Prüfung wie die Start-URL
    (Schema, Host), kein Wechsel von https auf http, höchstens MAX_UMLEITUNGEN. Beim Wechsel auf einen
    anderen Host gehen die Zugangsdaten nicht mit."""
    from urllib.parse import urljoin, urlsplit
    sp = urlsplit(url)
    host0 = sp.hostname
    for n in range(MAX_UMLEITUNGEN + 1):
        r = http.request(methode, url, allow_redirects=False, **kw) if methode != "GET" \
            else http.get(url, allow_redirects=False, **kw)
        code = getattr(r, "status_code", 0)
        if code not in (301, 302, 303, 307, 308):
            return r
        ort = (getattr(r, "headers", None) or {}).get("Location") or ""
        close = getattr(r, "close", None)
        if close:
            close()
        if n >= MAX_UMLEITUNGEN:
            raise KalenderFehler("Zu viele Umleitungen")
        neu = urlsplit(urljoin(url, ort))
        if not ort or neu.scheme not in _schemata() or not neu.hostname:
            raise KalenderFehler("Umleitung nicht erlaubt")
        if urlsplit(url).scheme == "https" and neu.scheme != "https":
            raise KalenderFehler("Umleitung nicht erlaubt")
        if neu.hostname != host0:
            kw = dict(kw)
            kw.pop("auth", None)
        if code == 303 and methode != "GET":
            methode = "GET"
            kw = {k: v for k, v in kw.items() if k not in ("data", "headers")}
        url = neu.geturl()
        if _uhr() > ende:
            raise KalenderFehler("Zeitüberschreitung")
    raise KalenderFehler("Zu viele Umleitungen")


def holen(quelle, klartext_url, kennwort, von, bis, http=None, verify=True):
    """Ruft den Kalender ab und gibt ICS-Bytes zurück. Fehler: KalenderFehler mit kurzem Text
    (ohne URL, Benutzer oder Kennwort). Ohne `http` gilt die Gesamtfrist ABRUF_ZEITLIMIT ab
    dem Verbindungsaufbau (`verify` nur für Tests abschaltbar), auch bei tröpfelnden Headern oder Daten (Wächter schließt die Sockets)."""
    import requests
    frist = ABRUF_ZEITLIMIT
    ende = _uhr() + frist
    wd = sess = None
    if http is None:
        wd = _Waechter(frist)
        sess = http = _sitzung(wd, verify)
        wd.start()
    auth = (quelle.get("benutzer") or "", kennwort or "") if quelle.get("benutzer") else None

    def zu_spaet():
        if wd is not None and wd.abgelaufen.is_set():
            raise KalenderFehler("Zeitüberschreitung")
    try:
        if quelle.get("art") == "caldav":
            r = _anfrage(http, "REPORT", klartext_url, ende, data=(_REPORT % (_utc(von), _utc(bis))).encode(),
                         headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                         auth=auth, timeout=frist, stream=True)
            _pruefe_status(r)
            inhalt = _lesen(r, ende)
            zu_spaet()
            return _caldav_zusammen(inhalt)
        r = _anfrage(http, "GET", klartext_url, ende, auth=auth, timeout=frist, stream=True)
        _pruefe_status(r)
        inhalt = _lesen(r, ende)
        zu_spaet()
        if b"BEGIN:VCALENDAR" not in inhalt:
            raise KalenderFehler("Kein Kalender")
        return inhalt
    except KalenderFehler:
        raise
    except requests.Timeout:
        raise KalenderFehler("Zeitüberschreitung") from None
    except (requests.RequestException, OSError):
        if wd is not None and wd.abgelaufen.is_set():
            raise KalenderFehler("Zeitüberschreitung") from None
        raise KalenderFehler("Nicht erreichbar") from None
    finally:
        if wd is not None:
            wd.stop()
        if sess is not None:
            sess.close()
