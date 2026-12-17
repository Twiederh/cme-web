# Bericht: Standort-Proxy, Teil T1 (Telefonie über den Tunnel, Notbetrieb)

Entwurf: `2026-12-16-standort-proxy-design.md`, Plan: `docs/superpowers/plans/2026-12-16-standort-proxy-t1.md`.
Branch `standort-proxy` (von `main` 98ece03), Stand 17.12.2026. Nur `ANLAGE=asterisk`; mit `ANLAGE=cme` ist die
erzeugte `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`, Fixture unverändert).

## Was gebaut ist

**Zentrale**
- `standort_proxy.py`: Proxy-Daten je Standort (DB-Version 7: `proxy`, `wg_ip`, `wg_pub`, `token_hash`,
  `gekoppelt`, `zuletzt`). `POST/DELETE /api/anlage/standort/<id>/proxy` (Einrichten mit öffentlichem Schlüssel des
  Proxys, Entkoppeln), `GET /client/v1/standort/daten` mit `Authorization: Bearer <Token>` (nur sha256 gespeichert).
  Antwort: Notrufleitung (Host, Port, Transport, Benutzer, Kennwort), Absender je Anschluss im Format der Leitung,
  `standard` (erste Rufnummer der Notrufleitung), Ziele 110/112 (und `NOTRUF_TEST`, nur Testanlage). Schreibt
  `wg/peers.conf` und `standorte` bei jedem Start und jeder Änderung.
- Dienst `wg` (aus dem Kamailio-Image, `kamailio/wg.sh zentrale`): Tunnel `cme-wg`, `${WG_NETZ}.1/24`, UDP 51820,
  `AllowedIPs` je Peer /32, nftables `inet cme-wg` verbietet Forwarding zwischen Peers. Ohne `STANDORTE=1` beendet
  er sich sofort mit 0 (Karte „Dienste“: „aus (keine Standorte)“). Fasst ein fremdes `cme-wg` nicht an.
- Kamailio der Zentrale (`WITH_STANDORTE`): `listen=tcp:${WG_NETZ}.1:5060`, Path (`path_mode 2`), Geräteadresse aus
  `X-CME-Quelle` mit Standort-Präfix (`st<id>/ip:port`, keine Verwechslung gleicher LAN-Adressen an zwei Standorten),
  Weg zu Leitungen am Standort (`ZU_STANDORT`, Route-Parameter `cme-st`/`cme-ln` von Asterisk), Anrufe von Leitungen
  am Standort zu Asterisk (`VON_STANDORT_LEITUNG`). `line` wird im ganzen Asterisk-Betrieb aus R-URIs von Geräten
  entfernt. OPTIONS ohne Benutzer aus dem Tunnel bekommen sofort 200 (Prüfung des Proxys).
- rtpengine der Zentrale: Schnittstelle `tunnel/${WG_NETZ}.1`.
- Asterisk: Leitungen am Proxy-Standort mit `outbound_proxy=sip:<HOST_IP>:5064;lr;cme-st=…;cme-ln=…`,
  `endpoint_identifier_order=line,ip`; TLS-Leitungen und Leitungen ohne Anmeldung am Proxy-Standort werden nicht
  erzeugt (Hinweis im Tab Anlage).

**Standort** (`installation/docker-compose.standort.yml`, Projekt `cme-standort`, alles im Host-Netz)
- `wg` (`wg.sh standort`): Tunnel zur Zentrale, Keepalive 25 s, Abgleich alle 10 s, hält den einmal gewählten UDP-Port;
  startet `standort_abruf.py` (alle 60 s, schreibt `notruf.json` 0600, alte Daten bleiben bei Fehlern).
- `kamailio` (`KAMAILIO_ROLLE=standort`, `kamailio/standort.cfg.template`): Edge-Proxy ohne Registrar und ohne
  Kennwörter. LAN UDP/TCP 5060, zur Zentrale TCP im Tunnel. LAN-Adresse und Netz von der Schnittstelle der
  Standardroute (`LAN_IP` nur Überschreibung). Anmeldungen mit Path (received), jede neue Anfrage mit `X-CME-Quelle`.
  Fritz!Box: Contact mit dem `line`-Kürzel von Asterisk, Zuordnung in der htable `leitung` (db_text, bleibt über
  Neustarts). rtpengine-Sitzungen nicht angenommener Anrufe gibt `failure_route[FEHLER]` frei (Zähler je Call-ID).
- `rtpengine` (`RTPENGINE_ROLLE=standort`): Schnittstellen `lan` und `tunnel`.
- **Notbetrieb:** dispatcher prüft die Zentrale alle 5 s (OPTIONS über TCP im Tunnel), tot nach 2 Fehlschlägen.
  Dann vermittelt der Proxy selbst: Anmeldungen bekannter Geräte (htable `lokal`, Schlüssel Nummer + Quelle, gemerkt
  bei jeder 200 der Zentrale) mit höchstens 60 s, interne Anrufe an alle Geräte der Nummer am Standort (Medien direkt,
  ohne rtpengine), Notrufe über die Notrufleitung vor Ort mit Digest (`uac_auth`). Alles andere 503, fremde Nummer
  eines bekannten Geräts 403. Gespräche des Notbetriebs tragen `cme-nb=<Prüfwert>` im Record-Route und bleiben im LAN.

## Nachbesserungen in Task 7 (aus der Prüfung von Task 6)

1. **`cme-nb` fälschbar:** Der Wert ist jetzt ein Prüfwert (md5 aus Geheimnis und Call-ID, 16 Zeichen). Das Geheimnis
   erzeugt `entrypoint.sh` einmal im Datenordner (`db/nb_geheim`, 0600) und behält es über Neustarts, damit laufende
   Gespräche des Notbetriebs einen Neustart des Proxys überstehen. Ohne bzw. mit falschem Wert geht eine Folgeanfrage
   wie jede Anfrage aus dem LAN zur Zentrale; nur Anfragen aus dem LAN werden geprüft. Nachweis P10: LABs1 schickt
   außerhalb des Notbetriebs eine MESSAGE mit `Route: <sip:<Proxy>;lr;cme-nb=1>` bzw. `cme-nb=0123456789abcdef` an
   LABs3; LABs3 bekommt nichts. RED vorher: „Route mit cme-nb=1 wirkt: LABs3 bekam die Nachricht (SIP/2.0 200 OK)“.
2. **Notruf von jedem LAN-Gerät im Notbetrieb** (Entscheidung des Koordinators): Fehlt der `lokal`-Eintrag (neuer Port,
   Neustart, fremde Nummer), geht ein INVITE an ein Notrufziel trotzdem an die Notrufleitung, Absender =
   `notruf["standard"]` (nie die Nummer aus dem From). Andere Ziele bleiben 503. Erreichbar nur über `VOM_LAN`, also
   nur aus dem LAN des Proxys, nie aus dem Tunnel oder von außen. Nachweis P7: neues Gerät (21, neuer Port) wählt
   `NOTRUF_TEST` mit eigener und mit fremder Nummer (41) → Attrappe sieht From 06181900, Echo; dasselbe Gerät wählt 41
   → 503. RED vorher: „Notruf ohne Eintrag (From 21): ended, Status 503“.
3. **Contact ohne spitze Klammern:** `route[CONTACT_URI]` nimmt ohne Klammern nur die URI bis zum ersten `;` (die
   Parameter gehören zur Kopfzeile). Gilt für `REGISTER_LAN` (Ablage nach der Antwort der Zentrale) und
   `NB_REGISTER`. P6 meldet LABs2 (ohne Klammern) im Notbetrieb neu an; `lokal_passt` verlangt jetzt genau
   `sip:<nr>@<ip>:<port>`. RED vorher: „lokal 'sip:41@172.30.83.20:35547;transport=udp|udp'“.
4. **`o:<ci>` doppelt abgezogen?** Nein. Geprüft mit Kamailio 5.8 aus dem Image (eigene Mini-Konfiguration mit
   `t_on_failure` und `t_relay`): Scheitert `t_relay` beim Senden (UDP „No route to host“, blackhole) oder beim
   Auflösen (DNS), gibt `t_relay` einen Fehler zurück, tm beendet die Transaktion, `failure_route` läuft nie (auch
   nicht nach 40 s). Fehler nach dem Senden (TCP-Verbindung, Zeitablauf) melden `t_relay` Erfolg und laufen nur über
   die failure_route. Keine Änderung, nur ein Kommentar an `RUF_ZURUECK`.
5. **BYE der Fritz!Box im Notruf:** P7 legt in der zweiten Runde von der Attrappe aus auf (`channel request hangup
   all`). Das BYE kommt beim Gerät mit To = eigene Adresse und eigenes Tag, From mit dem Tag der Gegenseite an
   (uac setzt den ersetzten From zurück), das Gerät antwortet 200, die Attrappe hat keinen Kanal mehr. War schon vor
   der Änderung grün (kein Fehler, nur fehlender Test).
6. P10 wartet jetzt bis 130 s, bis Asterisk wieder bei der Attrappe angemeldet ist (P7 löscht die Anmeldung; einzeln
   nach P7 fehlte das line-Kürzel).

## Tests

- `tests/run.sh`: 50/50 ok, rc 0.
- Gezielt nach den Nachbesserungen: `los.sh P6 P7 P8 P9 P10 P14` → alle ok, rc 0 (P6 Notbetrieb nach 11 s,
  P7 From 06181900, P9 nach 30 s wieder an der Zentrale, P14 „36 angelegt, 38 freigegeben, offen 0“).
- Voller Lauf `PROJEKT=anlagetest-st NETZ=172.30.82 STANDORT_NETZ=172.30.83 tests/anlage/los.sh`: siehe unten
  „Voller Lauf“.
- `kamailio -c` für die vier Varianten der Zentrale (mit/ohne `WITH_EXT`, mit/ohne `WITH_STANDORTE`) und den Proxy: ok.

### Voller Lauf

- Erster voller Lauf (17.12.): 119/120 ok, D9 FEHLER „LABa hört [] statt sich selbst“; `OHNE_EXT=1` 5/5,
  `OHNE_STANDORTE=1` 9/9; rc 1. Das ist das zweite Mal, dass D9 im vollen Lauf scheitert. Befund aus den Protokollen:
  Kamailio und rtpengine der Zentrale arbeiten richtig. rtpengine hat 151 Pakete des Geräts an die Gegenstelle
  (172.30.82.32:10126) weitergegeben, von dort kam kein einziges Paket zurück. Die Gegenstelle (Asterisk-Attrappe,
  vom Branch unberührt) hat also nach dem 200 nicht geechot. Der SIP-Ablauf (rtpengine `offer` statt `answer` beim 200
  aus `onreply_route[MANAGE]`, Spawn-Meldungen der Gegenstelle) war im gescheiterten und im erfolgreichen Lauf gleich.
  D9 einzeln: ok nach 37 s. Einordnung: sporadisch, ohne Bezug zum Standort-Proxy. Vermutlich hängt es an der Last
  der zusätzlichen Container im vollen Lauf; belegt ist das nicht. D9 schreibt jetzt bei einem Fehlschlag die Kanäle
  und den SIP-Verlauf der Gegenstelle in die Meldung.
- Zweiter voller Lauf (17.12.): 120/120 ok (D9 nach 37 s), dazu `OHNE_EXT=1` 5/5 und `OHNE_STANDORTE=1` 9/9, rc 0,
  zusammen 134 Abläufe.

## Abweichungen vom Entwurf

- Schnittstelle heißt `cme-wg` statt `wg0` (auf Servern mit eigenem WireGuard gibt es oft schon `wg0`).
- `WG_NETZ` kommt in T1 aus der Umgebung (Standard `10.99.0`), nicht aus dem DB-Dokument `standorte`; Feld und Karte
  folgen in T2.
- Notrufziele nur `110`/`112` (und `NOTRUF_TEST`), keine Schreibweisen `0110`/mit Vorwahl. Das ist dieselbe Regel wie
  im Kontext `notruf` der Zentrale (`_11[02]`).
- Absender im Notbetrieb: neben dem Absender je Anschluss gibt es `standard` (erste Rufnummer der Notrufleitung) für
  Geräte von Anschlüssen anderer Standorte und für Notrufe ohne gemerkte Anmeldung.
- Notruf im Notbetrieb auch ohne bekannte Quelle (Entwurf: nur bekannte Geräte), siehe Nachbesserung 2.
- Kein `save()` am Proxy: `lokal` merkt sich nur das anmeldende Gerät (die Antwort der Zentrale nennt alle Kontakte
  der Nummer, auch solche an der Zentrale).
- Kürzel der Fritz!Box im Contact = `line`-Wert von Asterisk (Asterisk erkennt die Leitung zuerst am `line` im To).
- Statt `X-CME-Standort` vom Proxy erkennt die Zentrale den Standort an der Tunneladresse (htable `standort`) und
  das Gerät an `X-CME-Quelle`.
- `server_id` je Start zufällig (Proxy und Zentrale mit `ANLAGE=asterisk`): rtpengine hielt sonst Befehle nach einem
  Neustart von Kamailio für Wiederholungen (kein Ton).
- Mehr Abläufe als P1–P9: P0 (Tunnel), P10 (Fälschungen), P11 (Neustart der Zentrale), P12 (gleiche LAN-Adresse an
  zwei Standorten), P13 (Tunnel ohne Quelle), P14 (rtpengine des Proxys gibt frei).

## Grenzen

- Notruf im Notbetrieb hängt an der Notrufleitung des Standorts (Leitung vor Ort, UDP/TCP, kein TLS). Ohne sie: 503.
  Für Notrufe gelten keine Grenzen der Leitung (Minuten, Anzahl), wie an der Zentrale.
- Jedes Gerät im LAN des Proxys kann im Notbetrieb die Notrufziele wählen (wie ein analoges Telefon), mit der Nummer
  der Notrufleitung als Absender.
- Notbetrieb kennt nur Geräte, die seit dem letzten Leeren von `lokal` über die Zentrale angemeldet waren.
- `fr_timer` 3000 im Proxy gilt für alle Transaktionen, auch INVITEs ins LAN bis zur ersten vorläufigen Antwort
  (langsames Gerät oder Fritz!Box → 408 nach 3 s). Nötig, damit der Notbetrieb binnen 15 s erkannt wird.
- „Zentrale wieder erreichbar“ kann mehrfach im Protokoll stehen (einmal je Prozess).
- `htable.reload notruf` leert die Tabelle kurz vor dem Füllen: Ein Notruf genau in dem Augenblick findet keinen Weg
  (nur bei einer Änderung der Notrufleitung).
- Wird das Geheimnis `db/nb_geheim` gelöscht, enden Folgeanfragen laufender Gespräche des Notbetriebs bei der Zentrale.
- Late Offer am Proxy (INVITE ohne SDP) ist gebaut, aber ohne Ablauf.
- Startet `wg` am Standort neu, wechselt sein UDP-Port einmal; bis zum ersten Paket des Standorts (Handshake beim
  Start) erreicht die Zentrale ihn nicht.

## Offen für T2/T3

- Nebenbefund (auch in main, nicht Teil von T1): Bei Anrufen von draußen (`FROM_EXT`, `rtpengine_offer` in der
  Anfrage) schickt `onreply_route[MANAGE]` beim 200 ein zweites `offer` statt `answer` an rtpengine
  (`rtpengine_manage()` ohne Parameter). Der Ton läuft trotzdem (D1–D9 grün). Prüfen, ob dort ausdrücklich
  `rtpengine_answer` hingehört und ob das mit dem sporadischen D9 zusammenhängt.
- T2: Kopplung über die Oberfläche (Karte „Standorte“, Kopplungscode, `install.sh --standort`), Agent-Auftrag
  `standorte`, `WG_NETZ` in der DB samt Karte, `STANDORTE`/`WG_NETZ` in der Schlüsselliste der Einstellungen (main hat
  seit dem Abzweig die Einstellungen in der Oberfläche, `umgebung.py`), Statusseite je Standort, Mail bei Ausfall,
  eigenes Image `cme-wg` (braucht Workflow-Änderung).
- T2: `wg` zwischen `ip link add` und erstem `syncconf` beendet → fremd wirkendes `cme-wg`, Neustartschleife; Zugriff
  aus `cme-wg` ins LAN der Zentrale nicht gesperrt (Härtung).
- T3: echte Fritz!Box im Notbetrieb (nimmt sie ein INVITE mit Digest an, wenn die Anmeldung von Asterisk abgelaufen
  ist? sonst `uac_reg` im Proxy), echte Telefone (Gigaset) über den Tunnel, TCP zur Notrufleitung, Name statt IP für
  die Notrufleitung, `fr_timer` an echten Geräten beobachten.
- **Firewall:** An der Zentrale muss UDP 51820 von außen offen sein (Portweiterleitung am Router), am Standort reicht
  ausgehend UDP. Ohne Weiterleitung steht der Tunnel nie.
- CME-Stack: dasselbe Cookie-Problem von rtpengine nach einem Neustart von Kamailio allein besteht dort weiter
  (`server_id` nur mit `ANLAGE=asterisk` geändert; CME-Änderung braucht eine Entscheidung).
- Notruf an Quelle mit Port gebunden war die Ursache für Nachbesserung 2; für interne Anrufe im Notbetrieb gilt das
  weiter (neues Gerät, neuer Port → 503 bis zur nächsten Anmeldung über die Zentrale).
