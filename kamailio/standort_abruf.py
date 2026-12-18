#!/usr/bin/env python3
"""Standort-Proxy: holt alle 60 s die Daten des Standorts von der Zentrale (Notrufleitung, Absender je Anschluss).

GET <zentrale_url>/client/v1/standort/daten mit Authorization: Bearer <token>; beides steht in WG_DATA/standort.json
(Kopplung). HTTP nur an die Tunneladresse der Zentrale (zentrale_wg_ip, Port TUNNEL_WEB_PORT; „Zentrale verbindet“,
der Tunnel verschlüsselt), sonst nur HTTPS. Bei Erfolg: WG_DATA/notruf.json (0600, Antwort der Zentrale) und WG_DATA/abruf.ok (Zeit des Abrufs),
beide atomar. Bei Fehler bleibt die alte Datei stehen, der Notbetrieb arbeitet mit dem letzten Stand.
Der Token und die Zugangsdaten der Notrufleitung erscheinen nie im Protokoll. Nur Standardbibliothek.
"""
import http.client
import ipaddress
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WG_DATA = Path(os.environ.get("WG_DATA", "/data/wg"))
TAKT = 60
ZEITLIMIT = 15
PAUSE_MAX = 300                        # längste Pause nach HTTP 429 (Retry-After)
TUNNEL_WEB_PORT = 8091                 # cme-web der Zentrale durch den Tunnel (standort_proxy.TUNNEL_WEB_PORT)


class Gedrosselt(RuntimeError):
    """HTTP 429 der Zentrale: der nächste Versuch kommt erst nach `pause` Sekunden"""
    def __init__(self, text: str, pause: int):
        super().__init__(text)
        self.pause = pause


class _KeineUmleitung(urllib.request.HTTPRedirectHandler):
    """Den Token nie an eine andere Adresse mitschicken"""
    def redirect_request(self, *args, **kwargs):
        return None


_OEFFNER = urllib.request.build_opener(_KeineUmleitung)


def _oeffner():
    """Mit CA_DATEI (nur Installationstest, z. B. Pebble) ein eigener Vertrauensanker, sonst die Standardprüfung"""
    ca = os.environ.get("CA_DATEI", "").strip()
    if not ca:
        return _OEFFNER
    return urllib.request.build_opener(_KeineUmleitung, urllib.request.HTTPSHandler(
        context=ssl.create_default_context(cafile=ca)))


def _schreiben(pfad: Path, inhalt: bytes, rechte: int) -> None:
    tmp = pfad.with_name(f".{pfad.name}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte)
    with os.fdopen(fd, "wb") as f:
        f.write(inhalt)
        f.flush()
        os.fsync(f.fileno())           # erst auf der Platte, dann umbenennen: nach Stromausfall keine leere Datei
    tmp.replace(pfad)


def durch_tunnel(url: str, kopplung: dict) -> bool:
    """Genau http://<zentrale_wg_ip>:TUNNEL_WEB_PORT (ohne Pfad, Zugangsdaten, Abfrage): der Weg durch den Tunnel.
    zentrale_wg_ip muss <WG_NETZ>.1 sein: im /24 der eigenen wg_ip, auf .1, nicht die eigene Adresse."""
    zw, wg = kopplung.get("zentrale_wg_ip"), kopplung.get("wg_ip")
    if not isinstance(zw, str) or not isinstance(wg, str):
        return False
    try:
        z, w = ipaddress.IPv4Address(zw), ipaddress.IPv4Address(wg)
    except (ValueError, TypeError):
        return False
    netz = ipaddress.IPv4Network(f"{w}/24", strict=False)
    if z not in netz or z != netz.network_address + 1 or z == w:
        return False
    return url == f"http://{zw}:{TUNNEL_WEB_PORT}"


def abrufen() -> None:
    """Ein Abruf; wirft bei jedem Fehler eine Ausnahme mit Text ohne Geheimnisse"""
    try:
        kopplung = json.loads((WG_DATA / "standort.json").read_text(encoding="utf-8"))
        url, token = kopplung["zentrale_url"].rstrip("/"), kopplung["token"]
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        raise RuntimeError("standort.json fehlt oder ist unvollständig") from None
    if not url.startswith("https://") and not durch_tunnel(url, kopplung) \
            and os.environ.get("STANDORT_HTTP_ERLAUBT") != "1":
        raise RuntimeError("Zentrale nur über HTTPS erreichbar (nur HTTPS erlaubt)")
    anfrage = urllib.request.Request(url + "/client/v1/standort/daten", headers={"Authorization": f"Bearer {token}"})
    try:
        with _oeffner().open(anfrage, timeout=ZEITLIMIT) as antwort:
            koerper = antwort.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            try:
                pause = int(e.headers.get("Retry-After", ""))
            except (TypeError, ValueError):
                pause = TAKT
            raise Gedrosselt(f"{url}: HTTP 429", max(1, min(pause, PAUSE_MAX))) from None
        raise RuntimeError(f"{url}: HTTP {e.code}") from None
    except (OSError, ValueError, http.client.HTTPException) as e:   # HTTPException: abgebrochene Antwort u. Ä.
        raise RuntimeError(f"{url}: {type(e).__name__} {getattr(e, 'reason', '')}".rstrip()) from None
    try:
        daten = json.loads(koerper)
    except ValueError:
        raise RuntimeError(f"{url}: Antwort ist kein JSON") from None
    if not isinstance(daten, dict) or daten.get("ok") is not True:
        raise RuntimeError(f"{url}: Antwort ohne ok")
    _schreiben(WG_DATA / "notruf.json", koerper, 0o600)
    _schreiben(WG_DATA / "abruf.ok", f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode(), 0o644)


def main() -> int:
    letzter = None                     # Wechsel ins Protokoll, nicht jeden Fehlversuch
    while True:
        pause = TAKT
        try:
            abrufen()
            meldung = "Abruf ok"
        except Gedrosselt as e:
            meldung = f"Abruf fehlgeschlagen: {e}"
            pause = e.pause
        except RuntimeError as e:
            meldung = f"Abruf fehlgeschlagen: {e}"
        except Exception as e:         # nie den Abruf beenden; nur der Typ, der Text könnte Geheimnisse enthalten
            meldung = f"Abruf fehlgeschlagen: unerwarteter Fehler {type(e).__name__}"
        if meldung != letzter:
            print(f"standort_abruf: {meldung}", flush=True)
            letzter = meldung
        time.sleep(pause)


if __name__ == "__main__":
    sys.exit(main())
