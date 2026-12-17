"""
waehlplan.py - Wählplan für Asterisk als eigene Anlage (ANLAGE=asterisk)

Reine Funktionen: Daten aus der Datenbank -> Text der Dateien cme/extensions_anlage.conf, cme/pjsip_anlage.conf und cme/mailboxes.conf.
Die festen Kontexte (anrufer, zum-geraet, holen, raus, notruf, herein, aufsprechen, abfragen) stehen in asterisk/etc-anlage/extensions.conf.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote

import konferenz
import menue

WIEDERHOLEN = 30    # Sekunden bis zum nächsten Anmeldeversuch, wenn die Gegenstelle nicht antwortet


def pausen(l: dict) -> tuple[int, int]:
    """(Sekunden ohne Antwort, Sekunden nach Ablehnung) bis zum nächsten Anmeldeversuch. Fritz!Box und TK-Anlage stehen im
    eigenen Netz und sperren nicht wegen vieler Versuche: Dort heilt eine Ablehnung nach 30 s, bei Providern erst nach 300 s."""
    return (10, 30) if l.get("art") in ("fritzbox", "trunk") else (WIEDERHOLEN, 300)
KLINGELN = 60       # Sekunden, einzelner Anschluss ohne Postfach
KOPF = "; von cme-web erzeugt, Änderungen gehen verloren\n"


@dataclass(frozen=True)
class Daten:
    """Zeilen der Tabellen als dicts; mitglieder einer Gruppe ist schon eine Liste"""
    standorte: list
    anschluesse: list
    gruppen: list
    rufnummern: list
    leitungen: list
    postfaecher: list | tuple = ()
    menues: list | tuple = ()       # Ansagemenüs wie mit CME (menue.py), dazu "ansage": WAV vorhanden,
                                    # "satz_dateien": vorhandene Sätze der Spracherkennung (Dateinamen ohne Endung)
    konferenzen: list | tuple = ()  # Konferenzräume im Format der CME (konferenz.py): id, name, number, pin, mpin, max, music, announce,
                                    # dazu ohne CME aufzeichnen (bool)
    aufnahme: dict = field(default_factory=dict)    # Aufzeichnung: enabled, mode, notice, leitungen (IDs), ansage (WAV vorhanden)
    voicemail: bool = True          # Modul Voicemail (modul.py); aus: keine Abfrage *98


def namen(d: Daten) -> dict[str, str]:
    """Nummer -> Name der Anschlüsse und Gruppen: was ein Menü per Durchwahl erreicht, für die Spracherkennung"""
    return {x["nummer"]: x["name"] for x in [*d.anschluesse, *d.gruppen]}


AUFLEGEN = ["Playback(vm-goodbye)", "Hangup()"]
HINWEIS = "/etc/asterisk/cme/sounds/rec-notice"    # Ansage "Das Gespräch wird aufgezeichnet" (cme-web schreibt rec-notice.wav)
AUFNAHME_DATEI = "/var/spool/asterisk/aufnahme"    # Eingang des Recorders, so sieht Asterisk ihn (aufnahme.EINGANG_ASTERISK)
FERTIG = "/usr/local/bin/aufnahme-fertig"          # asterisk/aufnahme-fertig
ECHOTEST = "*43"    # Testanruf: eigener Ton kommt zurück (fester Kontext echotest, Assistent und Statusseite hören mit)
RAUM_EVENT = "UserEvent(AufnahmeRaum,Kanal: ${CHANNEL(name)})"     # aufnahme.py schließt die Datei der Leitung ab


def text(name: str) -> str:
    """Anzeigename für den Wählplan: alles, was dort eine Bedeutung hat, wird ein Leerzeichen"""
    return re.sub(r"\s+", " ", re.sub(r"[^\w .'&+/@-]", " ", str(name or ""))).strip()[:60]


def e164(gewaehlt: str, vorwahl: str) -> str:
    """Rufnummer mit Landesvorwahl oder "". Dieselben Regeln wie der Kontext e164 im Wählplan."""
    if gewaehlt.startswith("+"):
        nr = gewaehlt
    elif gewaehlt.startswith("00"):
        nr = "+" + gewaehlt[2:]
    elif gewaehlt.startswith("0"):
        nr = "+49" + gewaehlt[1:]
    else:
        nr = f"+49{vorwahl}{gewaehlt}" if vorwahl and gewaehlt else ""
    return nr if re.fullmatch(r"\+(?!490)[1-9][0-9]{4,16}", nr) else ""


def format_nummer(format: str, nr: str) -> str:
    """Schreibweise der Leitung für eine Nummer +49…: dasselbe wie der Kontext format im Wählplan (extensions.conf)"""
    if format == "ohneplus":
        return nr[1:]
    if format == "national":
        return "0" + nr[3:] if nr.startswith("+49") else "00" + nr[1:]
    return nr


def _klingeln(nummern: list[str], sekunden: int) -> str:
    # r: Asterisk meldet dem Anrufer das Klingeln selbst. b: Nummer und Anrufer am Kanal zum Gerät (zum-geraet)
    # WAHLOPTION: setzt der Kontext herein
    ziele = "&".join(f"PJSIP/{n}@kamailio" for n in nummern)
    return f" same => n(klingeln),Dial({ziele},{int(sekunden)},${{WAHLOPTION}}rb(zum-geraet^s^1(${{GERAET}})))"


def _postfaecher(d: Daten) -> dict[str, dict]:
    return {p["nummer"]: p for p in d.postfaecher if p["eingeschaltet"]}


def mailboxes(d: Daten) -> str:
    """Postfächer für app_voicemail: Nummer => PIN,Name,E-Mail,Pager,Optionen"""
    namen = {x["nummer"]: text(x["name"]) for x in [*d.anschluesse, *d.gruppen]}
    out = KOPF
    for n, p in _postfaecher(d).items():
        out += f"{n} => {p['pin']},{namen.get(n) or n},{p['email']}" + (",,attach=yes|delete=no" if p["email"] else "") + "\n"
    return out


def aktion_anlage(a: dict, d: Daten) -> list[str]:
    """Wählplan einer Aktion im Ansagemenü. Nur ausdrücklich vorhandene Ziele, alles andere legt auf:
    ein Anrufer von draußen kommt so nie nach draußen, an *98, *8, 110/112 oder auf ein Muster."""
    kind, ziel = a.get("action"), str(a.get("target") or "")
    if kind == "dial" and ziel in {x["nummer"] for x in [*d.anschluesse, *d.gruppen]}:
        return ["Playback(transfer)", f"Goto(von-geraet,{ziel},1)"]
    if kind == "voicemail" and ziel in _postfaecher(d):
        # DIALSTATUS leeren: Ein Anrufer, der nach einem angenommenen Gespräch zurück ins Menü kam, trägt noch ANSWER,
        # und [aufsprechen] legte dann auf
        return ["Set(DIALSTATUS=)", f"Set(POSTFACH={ziel})", "Goto(aufsprechen,s,1)"]
    if kind == "ivr" and ziel in {str(m["id"]) for m in d.menues}:
        return [f"Goto(ivr-{ziel},s,1)"]
    if kind == "conf" and ziel in {str(r["id"]) for r in d.konferenzen}:
        return [f"Goto(conf-{ziel},s,1)"]
    if kind == "repeat":
        return ["Goto(s,menu)"]
    return list(AUFLEGEN)


def aufnahme_modus(d: Daten) -> str:
    """"" (aus), "always" oder "demand" """
    a = d.aufnahme
    if not a.get("enabled"):
        return ""
    return "demand" if a.get("mode") == "demand" else "always"


def hinweis_an(d: Daten) -> bool:
    """Ansage "wird aufgezeichnet" vor dem Gespräch: eingeschaltet und die WAV ist da"""
    return bool(aufnahme_modus(d) and d.aufnahme.get("notice") and d.aufnahme.get("ansage"))


def raum_aufzeichnen(d: Daten, r: dict) -> bool:
    """Wird dieser Raum aufgezeichnet? Nur im Modus always: im Modus demand schaltet cme-web Gespräche zu, Räume gehören nicht dazu."""
    return bool(r.get("aufzeichnen") and aufnahme_modus(d) == "always")


def confbridge(d: Daten) -> str:
    """confbridge_anlage.conf: Profile aller Räume. Wartemusik ohne CME nur die Klasse default."""
    return KOPF + "".join(
        "\n" + konferenz.profile({**r, "name": text(r["name"])}, lambda m: m,
                                 aufnahme=(AUFNAHME_DATEI, FERTIG) if raum_aufzeichnen(d, r) else None)
        for r in d.konferenzen)


def aufnahme_kontext(d: Daten) -> list[str]:
    """[aufnahme]: je aufgezeichneter Leitung eine Zeile mit dem Modus, dazu hinweis, wenn die Ansage gespielt wird.
    Der feste Kontext aufzeichnen (extensions.conf) liest das. Ohne Aufzeichnung steht hier nur ein Kommentar."""
    out = ["", "; Aufzeichnung: Leitungen, die aufgezeichnet werden (Modus), und ob die Ansage gespielt wird", "[aufnahme]"]
    modus = aufnahme_modus(d)
    if not modus:
        return out + ["; Aufzeichnung aus"]
    vorhanden = {l["id"] for l in d.leitungen}
    ids = [i for i in dict.fromkeys(int(x) for x in d.aufnahme.get("leitungen") or []) if i in vorhanden]
    out += [f"exten => {i},1,Return({modus})" for i in sorted(ids)]
    if hinweis_an(d):
        out.append("exten => hinweis,1,Return(1)")
    return out


# Bindestrich zuerst: am Ende gilt er in FILTER als Bereich ab @ und fällt weg (in Asterisk 20 geprüft)
ADRESSE_MERKEN = ["Set(__ADRESSE=${FILTER(-a-z0-9._+@,${PJSIP_HEADER(read,X-CME-Adresse)})})",
                  'ExecIf($["${ADRESSE}" = ""]?Hangup(1))',
                  "Set(CALLERID(num)=${ADRESSE})"]


def von_adresse(d: Daten) -> list[str]:
    """[von-adresse]: Anrufe von draußen über eine Adresse (name@<eigene Domain>, Ziel aus X-CME-Ziel). Nur ausdrücklich
    erzeugte interne Ziele, kein Muster: Nichts führt nach draußen, an 110/112, *98, *8 oder *43. Anschlüsse und Gruppen
    klingeln über die Marke klingeln, also ohne Gosub(anrufer): Der Anrufer wird nie als Gerät erkannt. Die Adresse
    (vererbt) wird Anrufernummer, so passt auch keine Nummer eines Anschlusses (ein Anrufer sip:21@… ist nicht Anschluss 21);
    [anrufer] lässt Kanäle mit ADRESSE ohne Rechte, [zum-geraet] gibt sie Kamailio als X-CME-Adresse mit."""
    ziele = [*((x["nummer"], f"Goto(von-geraet,{x['nummer']},klingeln)") for x in [*d.anschluesse, *d.gruppen]),
             *((m["number"], f"Goto(ivr-{m['id']},s,1)") for m in d.menues),
             *((r["number"], f"Goto(conf-{r['id']},s,1)") for r in d.konferenzen)]
    out = ["", "; Anrufe von draußen über eine Adresse: nur interne Ziele, alles andere legt auf", "[von-adresse]"]
    for nummer, sprung in ziele:
        out += [f"exten => {nummer},1,{ADRESSE_MERKEN[0]}", *(f" same => n,{z}" for z in [*ADRESSE_MERKEN[1:], sprung])]
    return out + ["exten => adresse,1,Hangup(1)", "exten => _X!,1,Hangup(1)", "exten => s,1,Hangup(1)"]


def extensions(d: Daten) -> str:
    faecher = _postfaecher(d)

    def danach(nummer: str) -> list[str]:
        """Niemand hat abgenommen"""
        return [f" same => n,Set(POSTFACH={nummer})", " same => n,Goto(aufsprechen,s,1)"] if nummer in faecher else [" same => n,Hangup()"]

    out = [KOPF + "[von-geraet]",
           "; Übernehmen (INVITE mit Replaces) braucht ein vorhandenes Ziel, der Wählplan läuft dabei nicht",
           "exten => uebernehmen,1,Hangup(21)",
           "exten => *8,1,Goto(holen,s,1)",
           *(["exten => *98,1,Goto(abfragen,s,1)", "exten => _*98X!,1,Goto(abfragen,${EXTEN:3},1)"] if d.voicemail else []),
           f"exten => {ECHOTEST},1,Goto(echotest,s,1)",
           # Anruf von draußen an name@<eigene Domain>: Kamailio nennt das Ziel (nur Ziffern) und die Adresse des Anrufers.
           # Ein Gerät, das selbst adresse wählt, kommt ohne X-CME-Ziel an und landet in [von-adresse] beim Auflegen.
           "exten => adresse,1,Goto(von-adresse,${FILTER(0-9,${PJSIP_HEADER(read,X-CME-Ziel)})},1)",
           "exten => 110,1,Goto(notruf,110,1)",
           "exten => 112,1,Goto(notruf,112,1)"]
    # Interne Nummern haben höchstens 5 Stellen und gehen vor. Alles andere prüft der Kontext raus.
    for muster in ("_+X.", "_0X.", "_[1-9]XXXX!", "_11X"):
        out += [f"exten => {muster},1,Set(GEWAEHLT=${{FILTER(0-9+,${{EXTEN}})}})",
                " same => n,Set(FREMD=$[${LEN(${EXTEN})} - ${LEN(${GEWAEHLT})}])",
                " same => n,Goto(raus,s,1)"]
    for a in d.anschluesse:
        out += [f"exten => {a['nummer']},1,Gosub(anrufer,s,1)",
                _klingeln([a["nummer"]], faecher[a["nummer"]]["sekunden"] if a["nummer"] in faecher else KLINGELN), *danach(a["nummer"])]
    for g in d.gruppen:
        out += [f"exten => {g['nummer']},1,Gosub(anrufer,s,1)", _klingeln(g["mitglieder"], g["sekunden"]), *danach(g["nummer"])]
    out += [f"exten => {m['number']},1,Goto(ivr-{m['id']},s,1)" for m in d.menues]
    out += [f"exten => {r['number']},1,Goto(conf-{r['id']},s,1)" for r in d.konferenzen]
    # **<Nummer>: klingelndes Gespräch eines Anschlusses heranholen (Besetztanzeige). Nur für Anschlüsse und nur für Geräte:
    # Anrufer von draußen (Leitung, Adresse, REFER) haben nach Gosub(anrufer) keine ANLAGE_NR und legen auf.
    for a in d.anschluesse:
        out += [f"exten => **{a['nummer']},1,Gosub(anrufer,s,1)", ' same => n,GotoIf($["${ANLAGE_NR}" = ""]?weg)',
                f" same => n,Pickup({a['nummer']}@PICKUPMARK)", " same => n(weg),Hangup()"]
    out += von_adresse(d)
    out += ["", "; eingeschaltete Postfächer", "[postfach]", *(f"exten => {n},1,Return()" for n in faecher)]
    out += ["", "; Nummer und Name am Kanal eines Anschlusses, für den Anrufer und den Angerufenen", "[anschluss]"]
    for a in d.anschluesse:
        n = a["nummer"]
        out += [f"exten => {n},1,Set(ANLAGE_NR={n})", f" same => n,UserEvent(AnlageNr,Nummer: {n})", f" same => n,Set(CALLERID(num)={n})",
                f" same => n,Set(CALLERID(name)={text(a['name']) or n})", " same => n,Return()"]
    out += ["exten => _X!,1,Hangup(21)"]

    orte, nummern = {s["id"]: s for s in d.standorte}, {r["e164"]: r for r in d.rufnummern}
    da = {l["id"] for l in d.leitungen if erzeugt(d, l)}
    out += ["", "; Rechte eines Anschlusses nach draußen", "[abgehend]"]
    for a in d.anschluesse:
        ort = orte[a["standort"]]
        eigene = nummern[a["abgehend"]]["leitung"] if a["abgehend"] else None
        # Leitung ohne PJSIP-Abschnitte (Standort mit Proxy): nicht wählbar
        if eigene is not None and eigene not in da and any(l["id"] == eigene for l in d.leitungen):
            eigene = None
        # Notruf: Notrufleitung des Standorts, eigene Leitung, Leitungen am Standort, alle übrigen
        reihe = [ort["notruf_leitung"], eigene, *(l["id"] for l in d.leitungen if l["standort"] == ort["id"]),
                 *(l["id"] for l in d.leitungen)]
        reihe = [i for i in reihe if i is None or i in da]
        out += [f"exten => {a['nummer']},1,Set(VORWAHL={ort['vorwahl']})",
                f" same => n,Set(NOTRUF={''.join(f'{i}-' for i in dict.fromkeys(reihe) if i is not None)})"]
        if eigene is not None:
            out += [f" same => n,Set(ABGEHEND={a['abgehend']})", f" same => n,Set(_LEITUNG={eigene})"]
        out += [" same => n,Return()"]
    out += ["exten => _X!,1,Return()", "", "[leitung]"]
    for l in d.leitungen:
        erste = next((r["e164"] for r in d.rufnummern if r["leitung"] == l["id"]), "")
        out += [f"exten => {l['id']},1,Set(L_FORMAT={l['format']})", f" same => n,Set(L_AUSLAND={l['ausland']})",
                f" same => n,Set(L_MINUTEN={l['minuten']})", f" same => n,Set(L_GLEICHZEITIG={l['gleichzeitig']})",
                f" same => n,Set(L_NR={erste})", " same => n,Return()"]
    out += ["", "; eigene Rufnummern, von innen und von außen gewählt", "[eigene]"]
    menue_id = {m["number"]: m["id"] for m in d.menues}
    raum_id = {r["number"]: r["id"] for r in d.konferenzen}
    out += [f"exten => {r['e164']},1," + (f"Goto(ivr-{menue_id[r['ziel']]},s,1)" if r["ziel"] in menue_id
                                          else f"Goto(conf-{raum_id[r['ziel']]},s,1)" if r["ziel"] in raum_id
                                          else f"Goto(von-geraet,{r['ziel']},klingeln)") for r in d.rufnummern]
    def satz(m: dict, art: str, ext: str) -> str | None:
        datei = menue.satz_datei("menue", m["id"], art, ext)
        return f"/etc/asterisk/cme/sounds/{datei}" if datei in m.get("satz_dateien", ()) else None
    out += menue.kontexte(
        list(d.menues), [x["nummer"] for x in [*d.anschluesse, *d.gruppen]], lambda a: aktion_anlage(a, d),
        lambda m: f"/etc/asterisk/cme/sounds/menue-{m['id']}" if m.get("ansage") else "beep",
        vorspann=["Set(CHANNEL(language)=de)"], namen=namen(d), satz=satz)
    # Aufzeichnung an: Die Aufnahme einer Leitung (MixMonitor an ihrem Kanal) endet vor jedem Raum. Sonst zeichnete sie die
    # ganze Konferenz auf, ohne Häkchen und ohne Ansage für die anderen. Räume mit „Aufzeichnen“ zeichnet die Brücke auf.
    raum_stopp = [RAUM_EVENT, "StopMixMonitor()"] if aufnahme_modus(d) else None
    for r in d.konferenzen:
        out += konferenz.kontext({**r, "name": text(r["name"])}, hinweis=HINWEIS if raum_aufzeichnen(d, r) and hinweis_an(d) else None,
                                 vorher=raum_stopp)
    for l in d.leitungen:
        out += ["", f"[von-leitung-{l['id']}]"]
        if l["gerufen"] == "to":            # "Name" <sip:+49…@host>
            gerufen = ["TO=${PJSIP_HEADER(read,To)}", "TO=${CUT(TO,<,2)}", "TO=${CUT(TO,@,1)}", "GERUFEN=${CUT(TO,:,2)}"]
        elif l["gerufen"] == "fest":
            gerufen = ["GERUFEN=" + next((r["e164"] for r in d.rufnummern if r["leitung"] == l["id"]), "")]
        else:
            gerufen = ["GERUFEN=${EXTEN}"]
        out += [f"exten => _[+*0-9a-zA-Z]!,1,Set(LEITUNG={l['id']})", f" same => n,Set(VORWAHL={orte[l['standort']]['vorwahl']})",
                *(f" same => n,Set({g})" for g in gerufen), " same => n,Goto(herein,s,1)"]
    out += aufnahme_kontext(d)
    return "\n".join(out) + "\n"


def am_proxy(d: Daten, l: dict) -> bool:
    """Leitung an einem Standort mit Proxy (standort.proxy=1): sie läuft über Kamailio und den Proxy am Standort"""
    return any(s["id"] == l.get("standort") and s.get("proxy") for s in d.standorte)


def erzeugt(d: Daten, l: dict) -> bool:
    """Gibt es für die Leitung PJSIP-Abschnitte? Nicht am Standort mit Proxy, wenn sie TLS nutzt oder sich nicht anmeldet:
    Ohne Anmeldung gibt es keinen line-Parameter, an dem Asterisk eingehende Anrufe zuordnet."""
    return not (am_proxy(d, l) and (l["transport"] == "tls" or not l["anmelden"]))


def _abschnitt(name: str, **werte) -> str:
    # Leerzeichen nach dem =, sonst läse Asterisk ein > am Anfang als Teil von =>. Ein ; begänne einen Kommentar.
    return f"[{name}]\n" + "".join(f"{k} = {str(v).replace(';', chr(92) + ';')}\n" for k, v in werte.items() if v is not None)


def pjsip(d: Daten, host_ip: str) -> str:
    """Leitungen nach draußen. kennwort ist hier Klartext oder None. UDP läuft über transport-udp aus
    etc-anlage/pjsip.conf (Port 5080)."""
    out = [KOPF]
    # Leitungen am Standort mit Proxy gehen immer über transport-udp (zu Kamailio), brauchen also keinen eigenen
    for t in sorted({l["transport"] for l in d.leitungen if not am_proxy(d, l)} - {"udp"}):
        # nur für Verbindungen, die Asterisk selbst aufbaut, die Ports sind nicht veröffentlicht
        out.append(_abschnitt(
            f"transport-{t}", type="transport", protocol=t, bind="0.0.0.0:5080" if t == "tcp" else "0.0.0.0:5081",
            external_media_address=host_ip, external_signaling_address=host_ip,
            **({"method": "tlsv1_2", "verify_server": "yes", "ca_list_path": "/etc/ssl/certs"} if t == "tls" else {})))
    for l in d.leitungen:
        if not erzeugt(d, l):
            continue
        n, transport = f"leitung-{l['id']}", f"transport-{l['transport']}"
        # Am Standort mit Proxy geht alles über Kamailio (Port 5064, wie die Geräte); cme-st/cme-ln sagen ihm, wohin
        proxy = f"sip:{host_ip}:5064;lr;cme-st={l['standort']};cme-ln={l['id']}" if am_proxy(d, l) else None
        if proxy:         # Asterisk -> Kamailio immer UDP (Port 5064); ins LAN geht der Proxy nach server_uri (transport=...)
            transport = "transport-udp"
        auth = n if l["kennwort"] and l["benutzer"] else None
        konto = quote(l["benutzer"], safe="")
        param = "" if l["transport"] == "udp" else f";transport={l['transport']}"
        server = f"sip:{l['host']}:{l['port']}{param}"
        out.append(f"; {text(l['name'])}\n" + _abschnitt(
            n, type="endpoint", transport=transport, context=f"von-{n}", disallow="all", allow="g722,alaw,ulaw", aors=n,
            outbound_auth=auth, from_domain=l["host"], outbound_proxy=proxy,
            from_user=konto if konto and l["absender"] != "from" else None,
            send_pai="yes" if l["absender"] == "pai" else None,
            trust_id_inbound="yes", send_connected_line="no", allow_transfer="no", allow_overlap="no",
            media_encryption="sdes" if l["transport"] == "tls" else None,
            direct_media="no", rtp_symmetric="yes", force_rport="yes", rewrite_contact="yes", dtmf_mode="rfc4733", language="de",
            # am Proxy darf nur Kamailio (sendet von HOST_IP, wie der Endpunkt kamailio) die Leitung ansprechen: Wer das
            # line-Kürzel kennt und Port 5080 erreicht, kommt sonst als Leitung in deren Kontext
            deny="0.0.0.0/0.0.0.0" if proxy else None, permit=f"{host_ip}/255.255.255.255" if proxy else None))
        # Nachfragen (OPTIONS) nur ohne Anmeldung: Manche Provider antworten nicht, die Leitung gälte dann als tot
        out.append(_abschnitt(n, type="aor", contact=server, qualify_frequency=None if l["anmelden"] else 60))
        if not proxy:     # am Proxy kommt alles von Kamailio und wird am line-Parameter erkannt, nicht an der Adresse
            out.append(_abschnitt(n, type="identify", endpoint=n, match=l["host"]))
        if auth:
            out.append(_abschnitt(n, type="auth", auth_type="userpass", username=l["benutzer"], password=l["kennwort"]))
        if l["anmelden"]:
            # Asterisk gäbe sonst nach 10 Versuchen für immer auf, nach einer Ablehnung sofort. Mit fatal_retry_interval
            # versucht es auch nach 401 weiter, auth_rejection_permanent macht daraus die lange Pause (zustand()).
            out.append(_abschnitt(
                n, type="registration", transport=transport, outbound_auth=auth, server_uri=server, outbound_proxy=proxy,
                client_uri=f"sip:{konto}@{l['host']}", contact_user=konto, line="yes", endpoint=n, expiration=120,
                max_random_initial_delay=1,       # sonst wartet Asterisk nach Start und Änderung bis zu 10 s
                retry_interval=pausen(l)[0], forbidden_retry_interval=pausen(l)[1], fatal_retry_interval=pausen(l)[1], max_retries=1000000,
                auth_rejection_permanent="yes"))
    return "\n".join(out)
