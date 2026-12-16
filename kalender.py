"""Besetztanzeige: ICS-Kalender zu Belegt-Intervallen (reine Auswertung, ohne Netz).

Titel, Ort und Teilnehmer werden nur im Speicher dieser Funktionen gelesen und
nie zurückgegeben, gespeichert oder protokolliert."""
import os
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


def termin_bis(intervalle_, jetzt):
    """Ende des zusammenhängenden Termins, in dem `jetzt` liegt (Ende exklusiv), sonst None."""
    for a, b in _zusammenfassen(intervalle_):
        if a <= jetzt < b:
            return b
    return None
