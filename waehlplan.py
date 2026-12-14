"""
waehlplan.py - Wählplan für Asterisk als eigene Anlage (ANLAGE=asterisk)

Reine Funktionen: Daten aus der Datenbank -> Text der Dateien cme/extensions_anlage.conf und cme/pjsip_anlage.conf. Die festen Kontexte
(anrufer, zum-geraet, holen) stehen in asterisk/etc-anlage/extensions.conf.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

WIEDERHOLEN = 30    # Sekunden bis zum nächsten Anmeldeversuch, wenn die Gegenstelle nicht antwortet
KLINGELN = 60       # Sekunden, einzelner Anschluss
KOPF = "; von cme-web erzeugt, Änderungen gehen verloren\n"


@dataclass(frozen=True)
class Daten:
    """Zeilen der Tabellen als dicts; mitglieder einer Gruppe ist schon eine Liste"""
    standorte: list
    anschluesse: list
    gruppen: list
    rufnummern: list
    leitungen: list


def text(name: str) -> str:
    """Anzeigename für den Wählplan: alles, was dort eine Bedeutung hat, wird ein Leerzeichen"""
    return re.sub(r"\s+", " ", re.sub(r"[^\w .'&+/@-]", " ", str(name or ""))).strip()[:60]


def _klingeln(nummern: list[str], sekunden: int) -> str:
    # r: Asterisk meldet dem Anrufer das Klingeln selbst. b: Nummer und Anrufer am Kanal zum Gerät (zum-geraet)
    ziele = "&".join(f"PJSIP/{n}@kamailio" for n in nummern)
    return f" same => n,Dial({ziele},{int(sekunden)},rb(zum-geraet^s^1(${{GERAET}})))"


def extensions(d: Daten) -> str:
    out = [KOPF + "[von-geraet]",
           "; Übernehmen (INVITE mit Replaces) braucht ein vorhandenes Ziel, der Wählplan läuft dabei nicht",
           "exten => uebernehmen,1,Hangup(21)",
           "exten => *8,1,Goto(holen,s,1)"]
    for a in d.anschluesse:
        out += [f"exten => {a['nummer']},1,Gosub(anrufer,s,1)", _klingeln([a["nummer"]], KLINGELN), " same => n,Hangup()"]
    for g in d.gruppen:
        out += [f"exten => {g['nummer']},1,Gosub(anrufer,s,1)", _klingeln(g["mitglieder"], g["sekunden"]),
                " same => n,Hangup()"]
    out += ["", "; Nummer und Name am Kanal eines Anschlusses, für den Anrufer und den Angerufenen", "[anschluss]"]
    for a in d.anschluesse:
        n = a["nummer"]
        out += [f"exten => {n},1,Set(ANLAGE_NR={n})", f" same => n,Set(CALLERID(num)={n})",
                f" same => n,Set(CALLERID(name)={text(a['name']) or n})", " same => n,Return()"]
    out += ["exten => _X!,1,Hangup(21)"]
    return "\n".join(out) + "\n"


def _abschnitt(name: str, **werte) -> str:
    # Leerzeichen nach dem =, sonst läse Asterisk ein > am Anfang als Teil von =>. Ein ; begänne einen Kommentar.
    return f"[{name}]\n" + "".join(f"{k} = {str(v).replace(';', chr(92) + ';')}\n" for k, v in werte.items() if v is not None)


def pjsip(d: Daten, host_ip: str) -> str:
    """Leitungen nach draußen. kennwort ist hier Klartext oder None. UDP läuft über transport-udp aus
    etc-anlage/pjsip.conf (Port 5080)."""
    out = [KOPF]
    for t in sorted({l["transport"] for l in d.leitungen} - {"udp"}):
        # nur für Verbindungen, die Asterisk selbst aufbaut, die Ports sind nicht veröffentlicht
        out.append(_abschnitt(
            f"transport-{t}", type="transport", protocol=t, bind="0.0.0.0:5080" if t == "tcp" else "0.0.0.0:5081",
            external_media_address=host_ip, external_signaling_address=host_ip,
            **({"method": "tlsv1_2", "verify_server": "yes", "ca_list_path": "/etc/ssl/certs"} if t == "tls" else {})))
    for l in d.leitungen:
        n, transport = f"leitung-{l['id']}", f"transport-{l['transport']}"
        auth = n if l["kennwort"] and l["benutzer"] else None
        konto = quote(l["benutzer"], safe="")
        param = "" if l["transport"] == "udp" else f";transport={l['transport']}"
        server = f"sip:{l['host']}:{l['port']}{param}"
        out.append(f"; {text(l['name'])}\n" + _abschnitt(
            n, type="endpoint", transport=transport, context=f"von-{n}", disallow="all", allow="g722,alaw,ulaw", aors=n,
            outbound_auth=auth, from_domain=l["host"],
            from_user=konto if konto and l["absender"] != "from" else None,
            send_pai="yes" if l["absender"] == "pai" else None,
            trust_id_inbound="yes", media_encryption="sdes" if l["transport"] == "tls" else None,
            direct_media="no", rtp_symmetric="yes", force_rport="yes", rewrite_contact="yes", dtmf_mode="rfc4733", language="de"))
        # Nachfragen (OPTIONS) nur ohne Anmeldung: Manche Provider antworten nicht, die Leitung gälte dann als tot
        out.append(_abschnitt(n, type="aor", contact=server, qualify_frequency=None if l["anmelden"] else 60))
        out.append(_abschnitt(n, type="identify", endpoint=n, match=l["host"]))
        if auth:
            out.append(_abschnitt(n, type="auth", auth_type="userpass", username=l["benutzer"], password=l["kennwort"]))
        if l["anmelden"]:
            # Asterisk gäbe sonst nach 10 Versuchen für immer auf, nach einer Ablehnung sofort. Mit fatal_retry_interval
            # versucht es auch nach 401 weiter, auth_rejection_permanent macht daraus die lange Pause (zustand()).
            out.append(_abschnitt(
                n, type="registration", transport=transport, outbound_auth=auth, server_uri=server,
                client_uri=f"sip:{konto}@{l['host']}", contact_user=konto, line="yes", endpoint=n, expiration=120,
                retry_interval=WIEDERHOLEN, forbidden_retry_interval=300, fatal_retry_interval=300, max_retries=1000000,
                auth_rejection_permanent="yes"))
    return "\n".join(out)
