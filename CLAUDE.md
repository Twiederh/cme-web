# CLAUDE.md – cme-web / CME Phone

Weboberfläche und Dienste rund um eine Cisco CME (Call Manager Express) plus das eigene Softphone „CME Phone“ (iOS + macOS).
Sprache im Projekt: Deutsch (UI-Texte, Logs, Commit-Messages).

## Arbeitsregeln

- **Commits:** Der Nutzer committet und pusht normalerweise selbst. Commit-Befehle vorschlagen; nur selbst committen, wenn er es ausdrücklich sagt.
- **Keine E-Mail-Adressen und keine Passwörter** in Befehle, Code, Commits oder diese Datei schreiben.
- **`.github/workflows` nicht anfassen**, ohne vorher zu fragen. Die Workflows bauen die Docker-Images.
- Vor jedem Kommando sicherstellen, dass das Arbeitsverzeichnis `~/Projekte/cme-web` ist. Der alte Ordner „CME phone“ ist kein Git-Repo.

## Aufbau

| Teil | Ort | Zweck |
|---|---|---|
| cme-web (Flask) | `cme_web.py`, `phoneapp.py`, `sharedline.py`, … | Weboberfläche, Provisionierung der Apps (`/client/v1/...`), Shared-Line-Agent |
| Kamailio | `kamailio/` (Template `kamailio.cfg.template` → `/run/kamailio/kamailio.cfg`) | Registrar und Proxy für die Apps (TCP 5062), Push über push-relay, Weg zur CME über UDP 5064 (Contact des MOB-Pools) |
| rtpengine | `rtpengine/` | Medien-Anker: SRTP (SDES) zu den iOS-Geräten, RTP zur CME, Ports 40000–40199 |
| push-relay | `push-relay/relay.py` | APNs-Versand; läuft mit Host-Netz auf 127.0.0.1:8092 |
| Statusseite | `setupstatus.py`, `static/setup.js`, `dnsprovider.py` (Tab Einrichtung) | Prüft alle Einrichtungsschritte; „Einrichten“ mit Vorschau für Trusted-Liste, Codec-Klasse 3, Dial-Peers zu Kamailio, fehlende SRV-Einträge bei All-Inkl (KAS, Zugangsdaten aus `cme-acme.json`; SRV-Format record_aux = Priorität noch nicht gegen das echte KAS geprüft) (Konzept „Einrichtung und Anlagen-Unabhängigkeit“, Phase 1) |
| Jitsi (Jigasi) | `jitsi.py`, `static/jitsi.js` (Tab Jitsi) | Jigasi auf 192.168.2.111 per SSH einrichten, Räume (Nummer → Raum) für Kamailio und CME-Dial-Peers |
| asterisk, recorder, whisper | jeweilige Ordner | Voicemail/Aufnahme/Transkription |
| Betrieb ohne CME | `anlage.py` (Treiber), `anlage_asterisk.py`, `waehlplan.py`, `ami.py`, `halten.py`, `lampe.py`, `postfach.py`, `asterisk/etc-anlage/`, `static/anlage.html/.js` | `ANLAGE=asterisk`: Asterisk statt CME, siehe „Betrieb ohne CME“ |
| Softphone | `softphone/` (`CMEPhone` = iOS, `CMEPhoneMac` = Menüleisten-App, `Shared`) | baresip über `third_party/` (CMESIP.xcframework, C-Schicht `cmesip`), gemeinsamer `CMEPhone/Core/SIPManager.swift`; iOS mit CallKit und eigenem PushKit |

**Deployment:**
- GitHub Actions bauen die Images nach `ghcr.io/twiederh/...`.
- Auf docker01 (192.168.1.110) wird per Portainer gepullt und neu gestartet.
- Portainer deployt den Stack nach jedem Push auf `main` automatisch neu. Laufende Gespräche brechen dabei ab, also nicht während eines Tests pushen.
- Watchtower ist für alle Stack-Dienste per Label `com.centurylinklabs.watchtower.enable=false` ausgeschlossen (inzwischen ganz gelöscht).
- Portainer-GitOps für Stack `cmeconfig`: „Force redeployment“ muss aus sein. Sonst baut Portainer den Stack alle 5 min neu auf.
- Keine Testcontainer von Hand unter den Namen des Stacks (`cme-kamailio` …) starten: Dann scheitert „Pull and redeploy“, und die übrigen Container bleiben auf „Created“.
- Die CME ist für `show`-Befehle per `ssh thomas@192.168.1.4` erreichbar.
- Voicemail-Ansagen: deutscher 16-kHz-Satz von asterisksounds.org (2.11.19, CC BY-SA 3.0). `asterisk/Dockerfile` lädt ihn aus dem Internet Archive und prüft per SHA-256. Die alten GSM-Ansagen aus `asterisk-prompt-de` waren übersteuert und klangen mit G.722 nach periodischem Knacksen. Die Domain asterisksounds.org leitet inzwischen auf eine Casino-Seite um, also nicht von dort laden.
- CPU-Vorrang in den Compose-Dateien: Asterisk und Recorder `cpu_shares: 4096`, Kamailio 2048, rtpengine 4096, whisper 128 mit `cpus: 2`. Grund: whisper belegt beim Transkribieren alle 4 Kerne, die Ansagen stocken dann.

**Datenbank (`db.py`, seit 13.12.):** Die Einstellungen von cme-web liegen in `cme-web.db` im Volume `vm-config`, nicht mehr in `cme-*.json`, `phonebook.json` und `phonecfg.json`. Beim ersten Start werden die Dateien übernommen und bleiben als Sicherung liegen; Änderungen daran wirken nicht mehr. Wo hier noch von `cme-users.json` usw. die Rede ist, ist das Dokument gleichen Namens gemeint (`open_db(cfgdir).get("cme-users", {})`). Nur `cme-recording.json` wird weiter geschrieben, der Recorder liest sie. Zurück zu einer älteren Fassung: `python3 db.py --export <Konfigurationsordner> <Zielordner>`; vor einem erneuten Umstieg `cme-web.db*` löschen.

**Betrieb ohne CME (`ANLAGE=asterisk`, seit 13.12.):** eigener Stack `docker-compose.anlage.yml`, Plan in `docs/superpowers/plans/2026-12-12-eigenstaendiger-betrieb.md`. Mit `ANLAGE=cme` (Standard) ändert sich nichts; `kamailio.cfg` bleibt dafür Zeile für Zeile gleich (`tests/test_kamailio_cfg.py`, Teile für Asterisk stehen in `#!ifdef WITH_ASTERISK`).
- Kamailio prüft Anmeldung und Berechtigung (Nummer, `X-CME-Geraet`, fremde Replaces/REFER/Call-ID → 403) und steht vor Asterisk (UDP 5080) wie sonst vor der CME. Asterisk nimmt nur Anfragen von `HOST_IP` an.
- cme-web schreibt nur `[von-geraet]` und `[anschluss]` in den Wählplan, die festen Kontexte stehen in `asterisk/etc-anlage/extensions.conf`.
- Halten: `halten.py` hört über AMI mit, setzt sofort `held/<nummer>` (haltender Kanal, für `*8`) und meldet erst nach 3 s „Übernehmen“. `localTag` ist dabei das Tag von Asterisk.
- Hinweis-Anruf an die Tischtelefone (14.12.): Mit der Meldung nach 3 s ruft `halten.py` über AMI `Originate` die Nummer an (`Gehalten: <Name>` von `*8`, 10 s). Kamailio (`route HINWEIS_RUF`, Kopfzeile `X-CME-Call`) lässt Apps und das haltende Gerät aus. Wer abhebt, bekommt das Gespräch (Kontext `hinweis-ruf` → `holen`). Fortsetzen, Übernehmen oder ein neueres gehaltenes Gespräch beenden das Klingeln, immer mit Ursache 26 („woanders angenommen“), damit es nicht als verpasst zählt. Geprüft auf der Testanlage (S27) und am Gigaset N610 (14.12., SE ruft 21 an, Mac hält, Gigaset klingelt und nimmt an). Abschaltbar im Tab Anlage; dann geht stattdessen wie vorher eine SIP-Nachricht hinaus (`MessageSend`, `route TO_TELEFON`). Die beantwortet das N610 mit 200 OK, zeigt sie aber nicht an (getestet 14.12.; laut Hersteller nur N670/N870 mit Lizenz).
- tm schickt einem Gerät kein CANCEL, wenn sein 180 im selben Augenblick wie das 200 eines anderen eintrifft. Deshalb wartet `onreply_route[TO_APP]` dort 20 ms.
- Leitungen nach draußen (14.12., echte Leitung nur Deutsche Giganetz geprüft; Fritz!Box, TK-Anlage, andere Provider und Notruf nur gegen das simulierte Amt, TCP/TLS gar nicht; Bericht `docs/superpowers/specs/2026-12-14-eigenstaendiger-betrieb-bericht.md`): Endpunkt `leitung-<id>`, Kontexte `raus`, `herein`, `notruf`, `amt-kanal` in `extensions.conf`, Daten je Leitung von cme-web (`abgehend`, `leitung`, `eigene`, `von-leitung-<id>`). Die Regeln für Rufnummern stehen doppelt: `e164()` in `waehlplan.py` und Kontext `e164`.
  - Grenzen je Leitung: Minuten pro Tag (nur abgehend, AstDB `minuten/<id>/<Tag>`, Volume `asterisk`), Gespräche gleichzeitig (auch eingehende), Ausland samt 0900 und 118xx nur mit Freigabe. Laufende Gespräche zählen erst am Ende, bei mehreren gleichzeitig kann die Summe also über die Grenze gehen.
  - 110/112 gehen an allen Grenzen vorbei: Notrufleitung des Standorts, eigene Leitung, Leitungen am Standort, übrige. Tote Leitungen (`leitung-weg`, meldet cme-web alle 10 s) kommen zuletzt; „meldet sich an“ (kurz nach Start oder Änderung) gilt nicht als tot. Nie an einer echten Leitung testen.
  - Oberfläche (14.12., Tab Anlage): Leitungen, Rufnummern, Notrufleitung je Standort, Hinweise (`hinweise()` in `anlage_asterisk.py`). Nach dem Ändern des Zugangs (Server, Port, Transport, Benutzer, Kennwort) stößt cme-web `pjsip send register` an, sonst benutzt Asterisk ein neues Kennwort erst beim nächsten Auffrischen (bis 2 min „angemeldet“ trotz falschem Kennwort).
  - Deutsche Giganetz (erste echte Leitung, 14.12.): meldet eingehend in To und Zieladresse nur den Namen des Kontos, nicht die gerufene Nummer (sonst 404). Einstellung je Leitung „Gerufene Nummer bei Anrufen von draußen“ = „Nur der Kontoname“ (`gerufen=fest`, nur eine Rufnummer). Anrufer kommt als `0049…`.
  - Nummern ohne + (`49…`, z. B. sipgate): hinaus nach `format=ohneplus`, herein immer erkannt, wenn die gerufene Nummer mit + davor eine eigene ist; dann gilt es auch für den Anrufer (Ablauf A15). Bei `gerufen=fest` zählt dafür nur das Format. sipgate nicht echt geprüft: Die CME schickt dort `P-Preferred-Identity`, die Anlage `P-Asserted-Identity`.
  - Anrufe von draußen wählen die Geräte mit Option `I` (`WAHLOPTION`, gesetzt in `herein`): Sonst nannte die erste Antwort dem Provider manchmal Name und Nummer des Anschlusses (`P-Asserted-Identity`), trotz `send_connected_line=no`. Das ist ein Wettlauf in Asterisk, er fällt nur auf einem CPU-Kern auf; deshalb `cpuset: "0"` in `tests/anlage/docker-compose.test.yml` (Ablauf A14).
  - `AmtSperre` in `halten.py` legt auf, wenn zwei Leitungen allein verbunden sind.
- Voicemail (14.12., Bericht `docs/superpowers/specs/2026-12-14-voicemail-ohne-cme-bericht.md`): `app_voicemail`, Postfächer in der Tabelle `postfach`, cme-web schreibt `mailboxes.conf` und den Kontext `postfach`; feste Kontexte `aufsprechen` und `abfragen` (`*98`, `*98<Nummer>`). Lesen und Löschen: `nachrichten.py` (auch für die CME), Apps und Benutzerseite: `postfach.py`.
  - Asterisk nummeriert die Dateien beim Löschen um. Apps bekommen deshalb `m<msg_id>` statt `msg0000`.
  - Nach einem angenommenen Gespräch läuft der Wählplan weiter, wenn die andere Seite nach dem Übernehmen auflegt. Ohne die Prüfung `DIALSTATUS=ANSWER` landete der Anrufer dann im Postfach (Ablauf V14).
  - `VoiceMailMain` merkt sich Plätze und löscht erst beim Auflegen. Gleichzeitiges Löschen traf deshalb die falsche Nachricht (Ablauf V15). Je Postfach nur eine Abfrage (Kontext `allein`), und `postfach.py` lehnt Löschen und Verschieben solange ab. Mit der CME nicht behoben.
  - Eine am Telefon geänderte PIN liegt im Spool und gilt vor der aus cme-web, bis dort eine neue gespeichert wird. Asterisk lädt `mailboxes.conf` nur bei neuer Änderungszeit, deshalb fasst cme-web sie dann immer an.
  - Knopf „Voicemail“ der Apps (302): Kamailio macht daraus 603, damit klingelt auch kein anderes Gerät der Nummer weiter.
  - Nachrichtenanzeige (`lampe.py`): `PJSIPNotify` mit `message-summary` an Kamailio, das gibt sie nur an Tischtelefone weiter (`route TO_TELEFON`). Bei jeder Anmeldung eines Telefons kommt der Stand erneut. Das Gigaset N610 zeigt sie an (14.12.). Im AMI-Feld `Variable` stehen alle Angaben mit Komma in einer Zeile, nicht als Liste.
- Module lädt Asterisk einzeln (`modules.conf`, `autoload=no`). Fehlt eine Funktion, scheitert der Wählplan leise; `los.sh` sucht deshalb im Protokoll danach.

**Kommunikation cme-web → push-relay:**
- Beide nutzen das gemeinsame Volume `softphone-data` (in cme-web unter `/data/push`, im Relay unter `/data`).
- cme-web legt Jobs als `outbox/*.json` ab, `outbox_loop` im Relay verschickt sie.
- Jobs, die älter als 60 s sind, werden verworfen.

## Netz und Geräte

- **CME (vcube):** 192.168.11.4
- **Cisco 8845:** 192.168.11.46, Pool 4
- **Gigaset N610 IP Pro:** 192.168.11.6, Pool 1
- **Mac mini:** 192.168.7.116, Pool 6 (SIPMacMini)
- **iPhone (MOBIphone):** über Kamailio, MOB-Pool `MOB4961874191283`
- **Testnummer:** +4961874191283 („-283“), alle Geräte als Shared Line
- **Externer Zugang:** WireGuard-VPN. Fürs Klingeln unterwegs sorgt der APNs-Push über Kamailio.

## Eigenheiten der CME (hart erarbeitet)

**Codecs**
- Die CME hat keinen Transcoder. Wenn das übernehmende Gerät einen anderen Codec spricht als der Trunk (sipgate), meldet die CME `%VOICE_IEC-3-GW: CCAPI: Internal Error` und legt auf.
- Beim Übernehmen per `Replaces` antwortet die CME dem Gerät in der Reihenfolge **seines** Angebots, nicht nach ihrer Codec-Liste. Das übernehmende Gerät muss also den Codec des Trunks zuerst anbieten.
- Die CME schreibt in die cnf `<preferredCodec>g722-64</preferredCodec>` (ihr Codec-Name). Die 8845-Firmware (CUCM-Stand) versteht nur `g722` und setzt sonst PCMU an die erste Stelle. Deshalb überschreibt eine phonecfg-Regel in cme-web den Wert in `SEP5006AB818C20.cnf.xml` mit `g722`. Seitdem klappt die Übernahme Mac → 8845 (getestet 25.11.). Das 8845 liest die Datei nur beim Start: Bietet es beim Übernehmen PCMU zuerst an (Abbruch mit `Internal Error`), das Telefon neu starten (`voice register pool 4` → `restart`).
- **`create profile` nie direkt auf der CME ausführen** (13.12.): Die CME erzeugt dabei alle cnf-Dateien neu, die phonecfg-Anpassungen (u. a. `g722`) sind weg, und das 8845 lädt die falsche Datei beim nächsten Einschalten (es wird nachts ausgeschaltet). Nur Änderungen über cme-web setzen sie sofort wieder ein; sonst sieht cme-web alle 30 min nach (`phonecfg.watch`, Meldung „Telefon-Anpassungen: auf CME verloren, wieder eingesetzt“). Prüfen: `more flash:/its/SEP5006AB818C20.cnf.xml`, `preferredCodec` muss `g722` sein.
- Getestet und verworfen: `voice-class sip midcall-signaling passthru media-change` auf dial-peer 1/2. Die CME schickt das re-INVITE zum Trunk, wartet die Antwort aber nicht ab. `codec g722-64` direkt im Pool 4 funktioniert, ist aber für Anrufe nach draußen zu riskant (nur ein Codec).
- Ein Pool ohne Codec-Angabe bekommt G.729 angeboten. liblinphone kann kein G.729, die Folge ist 488. Deshalb setzt cme-web für MOB-Pools `voice-class codec 3` (G.722 + G.711), siehe `MOBILE_CODEC` in `phoneapp.py`.

**Halten auf der Shared Line**
- Die anderen Geräte sehen ein Halten nur, wenn der re-INVITE `Call-Info: <urn:x-cisco-remotecc:hold>` bzw. `<…:resume>` trägt (sendonly/sendrecv). `inactive` ist nicht nötig.
- Der From muss die CME-IP enthalten (`sip:<nr>@192.168.11.4`), nicht `cme.local`. Sonst ordnet die CME das Gespräch nicht der Shared Line zu.

**Übernehmen**
- Ein `INVITE` an die Remote-URI mit `Replaces: <call-id>;to-tag=<local-tag des Halters>;from-tag=<remote-tag (CME)>`.
- Ein re-INVITE, der noch einen `Replaces`-Header trägt, wird von der CME ignoriert („invalid IE content“). Deshalb baut `SIPManager.updateParams(for:)` die Parameter immer frisch, denn `createCallParams(call:)` kopiert Custom-Header mit.

- **Halten einer App bei angenommenen Anrufen** (gelöst 12.12.): Die CME bestätigte das Halten mit 200 OK, meldete es aber nicht an die Shared Line (kein `GEHALTEN` im dialog-NOTIFY, in `debug shared-line all` kein Ereignis) und beantwortete das Übernehmen mit 302 und `%VOICE_IEC-3-GW: C SCRIPTS: Internal Error`. Auffällig (Mitschnitte 12.12.): Bei jedem gescheiterten Halten hatte die CME beim Annehmen `Signalling Forking: Fork Leg: Created` gemeldet, beim 8845 nie. Das geschieht, wenn das 200 OK ein anderes To-Tag trägt als das erste 180 (mehrere Apps klingeln) oder das 180 keins hatte. Kamailio gibt deshalb das 180 nur bei genau einer App weiter (unverändert), bei mehreren gar keins (htable `ring` = 2; das Freizeichen kommt dann von 8845/Gigaset, bei reinen App-Nummern fehlt es evtl., nicht getestet). Unterdrückt wird mit `change_reply_status("100", …)`, nicht mit `drop`: Nach `drop` schickt tm dem Gerät kein CANCEL mehr, es klingelt nach dem Annehmen oder Auflegen weiter (im Testcontainer nachgestellt). Bestätigt 12.12. 14:25 (Build 459, iPhone und Mac klingelten): kein Fork Leg, `GEHALTEN` kam, Übernahme iPhone → 8845 → App ohne Fehler. Prüfen: `show voip trace sip-call-id <Call-ID>` nach `Fork Leg` durchsuchen. Widerlegt: fehlende `Remote-Party-ID` mit CME-IP (12:51 UTC vorhanden, Halten trotzdem nicht gemeldet), Aufzeichnung, MOB-Pool 8 mit gleicher Adresse.
- **„Nicht stören“ in den Apps** (12.12.): Konto mit `regint=0`, das Gerät meldet sich bei Kamailio ab (kein Push, kein INVITE). Ausgehend geht weiter. Abgemeldete Apps bekommen keine Mitteilung „Übernehmen“ (cme-web merkt sie sich in `app-abgemeldet.json`, gemeldet über `x-cme-app` mit Expires 0). War die App beim Einschalten nicht angemeldet, meldet sie sich erst an und dann ab, sonst bliebe eine alte Anmeldung stehen. iOS (13.12.): Nach dem Aufwachen ist die alte Verbindung tot, ohne dass baresip es merkt; die Abmeldung ging verloren, die App zeigte trotzdem „abgemeldet“. Die App meldet sich deshalb beim Einschalten immer erst über eine frische Verbindung an und dann ab (`signOffPending`). `applicationWillEnterForeground` in `CMEPhoneApp` wird vermutlich nie aufgerufen (SwiftUI-Scenes), beim Öffnen kommt jedenfalls keine Anmeldung. Kamailio entfernt bei jeder An-/Abmeldung frühere Contacts desselben Geräts (gleiche `+sip.instance` oder gleiche private Adresse).

**dialog-NOTIFY**
- Gehalten erscheint als `<param pname="+sip.rendering" pval="no"/>`. Cisco schreibt `pval`, nicht `pvalue`.
- Beim Fortsetzen fehlen `<local>`/`<remote>`.
- Partial-Notifies wiederholen sich. Die Regex muss `<dialog\s` lauten, sonst passt sie auch auf `<dialog-info`.

**403 Forbidden**
- Kommt bei doppelter Registrierung bzw. wenn ein Unregister nicht ankam.
- Die App versucht es alle 10 s erneut. Jabber-Modus: expires 60.

## Kamailio, rtpengine und Push

- **Anmeldung:** Kamailio prüft den Digest selbst (Realm = SIP-Domain). Die Passwörter kommen aus `/data/push/flexisip-passwd` von cme-web (MD5-HA1 aus Anmeldename, Realm und Passwort). `passwd2htable.py` macht daraus db_text-Tabellen, `entrypoint.sh` lädt sie alle 20 s neu. Die Nummer im To muss zum Anmeldenamen passen, sonst 403.
- Nach jeder Anmeldung schickt Kamailio cme-web einen NOTIFY (`Event: x-cme-app`, Port 5074), damit der Tab „Softphone“ das Gerät als angemeldet zeigt (`sharedline._app_registered`).
- Anmeldungen bleiben über Neustarts erhalten (usrloc in db_text im Volume `kamailio-data`). `max_expires` 604800, iOS meldet sich mit 7 Tagen an.
- **GRUU ist abgeschaltet** (`gruu_enabled 0`). Sonst nimmt liblinphone `sip:<nr>@cme.local;gr=…` als Contact, und UPDATE/BYE der CME an die App scheitern mit 478.
- **topos** versteckt die App-Adressen vor der CME (Speicher: db_text). Die Tabellen `topos_d`/`topos_t` müssen leere Spalten erlauben, das stellt `entrypoint.sh` beim Start sicher. Sonst „null value not allowed“, und eingehende Anrufe kommen nicht zur App.
- **Eingehend:** Kamailio schickt über push-relay (`GET /push` auf 127.0.0.1:8092) einen VoIP-Push an jedes Gerät mit `pn-prid` und wartet bis 30 s auf die Anmeldung (tsilo).
- **SRTP:** Geräte mit `pn-provider` im Contact (iOS) bekommen RTP/SAVP, alle anderen RTP/AVP. Pro Call-ID merkt sich Kamailio die Wahl (htable `srtp`), damit re-INVITEs der CME passen. `APP_SRTP=0` schaltet SRTP ab. Die iOS-App bietet über das Gateway immer SRTP an (nicht verpflichtend). Die iOS-App meldet sich über TLS 5061 am Gateway an (`sip-gw`, Prüfung gegen `Core/cacert.pem`), damit laufen die SDES-Schlüssel verschlüsselt. cme-web gibt TLS nur aus, wenn die App `tls=1` mitschickt und der Gateway-Name `SIP_GW_NAME` ist (`gateway_info`, `SIP_GW_TLS=0` schaltet ab).
- Der Mac meldete sich bis 29.11. direkt an der CME an (Pool 6), seitdem über Kamailio im MOB-Pool (siehe URIs).
- **Von außen** (seit 27.11., nur wenn `SIP_PUBLIC_DOMAIN` gesetzt ist und ein Zertifikat da ist; im Template `#!ifdef WITH_EXT`):
  - Kamailio hört auf TCP 5060, TLS 5061 und UDP 5067 (Router: UDP 5060 → 5067, advertise 5060) unter `SIP_GW_NAME`. Anfragen der CME an Anrufer draußen gehen über den Socket, der zum Transport des nächsten Hops passt (sonst protocol/port mismatch bei re-INVITE/BYE).
  - Bei Anrufen von draußen setzt Kamailio in alle Antworten und In-Dialog-Anfragen der CME (`route EXT_IDENT`) `P-Asserted-Identity` und `Remote-Party-ID` (`party=called`), Name aus dem Tab Benutzer (`sip-aliases` dritte Spalte, htable `n=<name>`, Schlüssel = Teil vor dem @ der gewählten Adresse). Die CME schickt bei Alias-Anrufen selbst keine Identität. Webex übernimmt den Namen nur, wenn die Adresse von der gewählten abweicht, deshalb `name@SIP_GW_NAME` (seit 28.11., a24e9b3). Folge: In der Webex-Anrufliste steht der Anruf als eigener Eintrag unter `thomas@sip-gw.wiederhol.de`, Rückruf dorthin noch nicht getestet. Abbruch-Pushes gehen nur an Apps mit `cme-srtp=1` im Contact (ab Build 353), ältere zeigen sie als neuen Anruf.
  - **URIs (29.11., Builds 410–414):** Die CME kann keine URIs und ersetzt die Domain des Anrufers durch ihre IP; den Benutzerteil kürzt sie auf 32 Zeichen. Deshalb bleiben URIs auf der Kamailio-Seite, zur CME gehen nur Rufnummern:
    - Eingehend (`FROM_EXT`): Absender für die CME ist ein Kürzel `*9` + 8 Ziffern (aus md5 der Adresse, je Adresse immer gleich), Anzeigename bleibt. htable `xn`: Kürzel → `name@domain`, `l<Kürzel>` → gewählter Name. `FROM_CME` setzt die echte Adresse für die Apps wieder ein (`uac_replace_from`).
    - Rückruf von 8845/Gigaset (29.11.): Dial-Peer 5067 der CME (`*9........` → 192.168.1.110:5066 UDP). Kamailio (`route CME_TO_EXT`, erkannt an `$Rp == CME_EXT_PORT`) schickt den Anruf per TLS an die gespeicherte Adresse, Absender = damals gewählter Name (sonst `r=<nummer>`), `ext=3` mit `xo` = CME-IP, RTP zu beiden Seiten. Dauerhaft: Kamailio schreibt jede neue Zuordnung als `XN:`-Zeile ins Protokoll, awk in `entrypoint.sh` hängt sie an `/data/kamailio/callbacks` an, beim Start baut `passwd2htable.py --callbacks` daraus die Tabelle `ext_callback` (90 Tage).
    - Ausgehend an `name@fremde-domain` (`TO_EXT_OUT`): direkt per TLS nach draußen, Absender wie die E-Mail-Adresse (sip-aliases: `r=<nummer>` → Name, `e=<name>` → Domain, sonst `SIP_PUBLIC_DOMAIN`), RTP nach draußen/SRTP zur App, `$sht(ext=>$ci) = 3`, htable `xo` = Adresse der App. Ohne Eintrag im Tab Benutzer 403. Die Apps bieten bei Adressen immer Video an (sonst nicht zuschaltbar).
    - Identität nach draußen (`EXT_IDENT`, `EXT_OUT_ID`) `name@<Domain>`: Domain je Benutzer wählbar im Tab Benutzer (`sip_domain` in `cme-users.json`, Haupt- oder weitere SIP-Domain), sonst die der E-Mail-Adresse; in `sip-aliases` als `@e <name> <domain>`. Grund: Webex führt `name@<Hauptdomain>` intern schon als Alias, der Nutzer nimmt deshalb eine weitere Domain als Absender. Der From nach draußen trägt den Namen aus dem Tab Benutzer (nicht den Telefonnamen der CME), PAI/RPID auch in Folgenachrichten der CME. Webex übernahm den Namen früher nur, wenn die Identität von der gewählten Adresse abwich.
    - Der Mac meldet sich dafür über Kamailio an (Schalter „Über Kamailio (Gateway)“, Konto `MOBmacmini`), mit `sipnat=outbound` (RFC 5626) und fester `+sip.instance`. Ohne outbound schloss baresip die TCP-Verbindung der Anmeldung, Kamailio erreichte den Mac nicht. Kamailio antwortet Anmeldungen mit `reg-id` mit `Require: outbound` und `Flow-Timer: 30`, sonst startet libre keinen CRLF-Keepalive und merkt einen Verbindungsabbruch (Neustart von Kamailio) erst beim Auffrischen nach ~9 min.
  - Anrufe an `<name>@<SIP_PUBLIC_DOMAIN>` werden über `sip-aliases` (`phoneapp.write_sip_aliases`, Quelle: E-Mail-Adressen im Tab Benutzer) auf eine Rufnummer abgebildet. Sie gehen über UDP 5066 an die CME, dort ist ein eigener Dial-Peer nötig (README Abschnitt 7).
  - Weitere Domains (Tab Softphone, „Weitere SIP-Domains“, `sip_domains`): `name@<weitere Domain>` wird wie `name@SIP_PUBLIC_DOMAIN` behandelt. In `sip-aliases` steht `@d <domain>`, in der htable `alias` der Schlüssel `@d=<domain>` (db_text, kein `:`). Die Apps bekommen die Liste als `gateway.domains`. Im DNS der Domain müssen SRV-Einträge auf `SIP_GW_NAME` zeigen. Das Zertifikat lautet nur auf `SIP_GW_NAME`.
  - **fail2ban** (seit 28.11., im Kamailio-Image, `cap_add: NET_ADMIN`): Kamailio schreibt jeden Fehlversuch aus dem Internet als `F2B: … von <IP>` (route `F2B`: falsches Passwort außer abgelaufener Nonce, Anmeldename passt nicht zur Nummer, REGISTER ohne TLS, unbekanntes Ziel). `entrypoint.sh` leitet die Ausgabe durch eine FIFO, awk kopiert diese Zeilen nach `/run/kamailio/f2b.log`. Nach `F2B_MAXRETRY` (10) in `F2B_FINDTIME` (1h) sperrt fail2ban die Adresse für `F2B_BANTIME` (1d, wächst bei Wiederholung) an TCP 5060/5061 und UDP 5067 (nftables, Tabelle `inet f2b-table`). Private Netze, HOST_IP und `SIP_PUBLIC_IP` sind ausgenommen. Status/Entsperren: `docker exec cme-kamailio fail2ban-client status cme-sip` bzw. `… set cme-sip unbanip <IP>`.
  - rtpengine hat dafür die Schnittstelle `ext` (öffentliche IP im SDP, `direction=ext`).
  - Das Zertifikat kommt aus `/data/push/tls` (cme-web, Tab Softphone → „Zertifikat für das SIP-Gateway“, `acme.py` mit lego per DNS-Challenge, Anbieter und Zugangsdaten wie im Nginx Proxy Manager, Verlängerung 30 Tage vor Ablauf). Fehlt es, kommt es aus Traefiks `acme.json`. Kamailio übernimmt ein neues binnen 20 s (`tls.reload`), braucht beim Start aber schon eins (sonst kein `WITH_EXT`).
  - **cme-web von unterwegs** (29.11.): `cme.wiederhol.de` gibt es öffentlich nicht (Platzhalter `*.wiederhol.de` → Webhoster, Zertifikat `*.kasserver.com`, App meldete „TLS error“). Die Apps weichen bei TLS-/Verbindungsfehlern auf `https://<SIP_GW_NAME>/client/v1/` aus (`ClientAPI.send`, Build 393). Öffentlich geht Port 443 an den Nginx Proxy Manager: Proxy Host `sip-gw.wiederhol.de` → https 192.168.1.110:443 (Traefik), Advanced `if ($uri !~ ^/client/v1/) { return 403; }` (nicht `$request_uri`, sonst kommt `/client/v1/../../api` durch), `proxy_ssl_server_name on; proxy_ssl_name sip-gw.wiederhol.de;` (ohne SNI bricht Traefik ab → 502). Traefik-Router `cme-web-app` (nur `/client/v1/`, Ratenbegrenzung). Für Traefik kommen die Anfragen aus dem LAN, deshalb muss die Sperre im Proxy Manager stehen.
  - Intern zeigt `sip-gw.wiederhol.de` auf docker01, und `_sip._tcp.wiederhol.de` im internen DNS zeigt auf CUCM/vcube.
- **Übergabe zwischen Apps derselben Nummer** (iPhone → iPad): Für die CME sind alle Apps einer Nummer EIN Pool, sie schickt dazu keine dialog-NOTIFYs. Hält eine App, meldet sie Call-ID und Tags an `/client/v1/held`, cme-web schickt den übrigen Apps die Mitteilung „Übernehmen“ (Build 367).
- Nimmt eine App an (200 OK), schickt Kamailio den übrigen geweckten Apps den Abbruch-Push (`$var(pc_keep)` = Adresse des annehmenden Geräts, bekommt keinen).
- Die CME und Webex schreiben beim Halten abgelehnte Streams als `m=video 0 RTP/AVP 255`. rtpengine lehnt dann das ganze SDP ab. Kamailio setzt 255 vorher auf 0 (`route FIX_PT`).
- Die Gültigkeit der Anmeldung steht bei den Apps nur im Contact (`;expires=`). `tobody.params` scheitert an `+u.sip!…`-Parametern, deshalb Regex.
- **Test-Stolperstein:** Ruft ein Gerät derselben Nummer (iPad → -283) an, gehört der Anruf zum MOB-Pool. Die CME schickt dem MOB-Pool dann keine dialog-NOTIFYs, es gibt also keinen Push beim Halten. Zum Testen von einer anderen Nummer anrufen.

**Jitsi (Jigasi)**
- CME ↔ Kamailio ↔ Jigasi über UDP 5068 (`CONF_PORT`). Kamailio setzt `Jitsi-Conference-Room` aus htable `conf` (Datei `conferences` von cme-web), Jigasi läuft ohne Registrar mit Proxy Kamailio und wird an seiner IP erkannt.
- CME: je Raum ein Dial-Peer (Beschreibung „Jitsi-Konferenz …“) zu 192.168.1.110:5068, Jigasi → CME über `voice class uri JITSI` (pattern `192\.168\.1\.110:5068`).
- **Warteraum (seit 28.11.):** Jicofo lässt Jigasi ohne Gastgeber nicht in den Raum (`not-authorized`, Auth-Typ XMPP mit loginUrl `jitsi.wiederhol.de`, Jigasi ist `@auth.…`), und Jigasi wiederholt nicht. Deshalb schickt Kamailio jeden Konferenzanruf zuerst an Asterisk (`route TO_CONFWAIT`, `sip:confwait@${ASTERISK_SIP}`, Header `X-CME-Room`). Asterisk (`[cme-confwait]`, Endpunkt `kamailio`, erkannt an 172.16.0.0/12 bzw. HOST_IP; Kamailio sieht Asterisk als HOST_IP:5060) wählt Jigasi über Kamailio an (`route CONF`, Quelle im Docker-Netz mit `X-CME-Room` → `TO_JIGASI`). Klappt es nicht, nimmt Asterisk an, ruft `/hooks/jitsi/confwait` auf (curl, Header-Datei `confwait.hdr`), spielt `conf-waitforleader` und Wartemusik und versucht es alle ~15 s bis ~30 min. Der Wählplan kommt aus `jitsi.confwait_dialplan` (cme-web schreibt `extensions_confwait.conf`, Wartemusik im Tab Jitsi).
- **Videobridge:** Sie konnte sich mindestens vom 25.09. bis 28.11. nicht bei Prosody anmelden (`SASLError … not-authorized`, Passwort von `jvb@auth.…` passte nicht zu `/etc/jitsi/videobridge/`). Folge: Jicofo „no bridge available“, Teilnehmer ohne Ton und Bild. Behoben per `prosodyctl register jvb auth.<domain> <Passwort aus jvb.conf>`. Prüfen mit `curl -s 127.0.0.1:8888/stats` auf dem Jitsi-Server, `bridge_count` muss 1 sein.
- **OIDC-Adapter (Pocket ID):** `AUTO_RETURN_TO_APP=true` per Drop-in `oidc-adapter.service.d/cme-web.conf`. `adapter.ts` merkt sich das Ergebnis je Auth-Code 60 s lang, weil Safari auf iOS tokenize doppelt aufruft (sonst `invalid_grant`, App als Gast). Ein Update des Adapters überschreibt das.
- **Lobby-Mitteilungen:** Prosody-Modul `mod_cme_lobby_notify.lua` (Text in `jitsi.LOBBY_LUA`, Knopf „In Prosody einrichten“) auf der Komponente `lobby.<domain>` meldet `muc-occupant-joined` per POST an `<CME_PUBLIC_URL>/hooks/jitsi/lobby` (Header `X-CME-Secret` = `lobby_secret` in `cme-jitsi.json`, `/hooks/` ist in `auth.OPEN_PATHS`). Ziele je Raum in „Benachrichtigen“: Nebenstellen → `phoneapp.notify_event` (iOS Alert-Push, Kategorie `JITSI_LOBBY`, Mac Long-Poll `/client/v1/events` → `LobbyWatcher.swift`), E-Mail über `VM_SMTP_*`. Gleicher Gast im selben Raum höchstens einmal pro 60 s.
- Gäste ohne Token (`guest.<domain>`) stehen in `token_verification_allowlist` (28.11.). Sonst lehnt Prosody sie ab, und die Jitsi-App meldet nur „Beitreten fehlgeschlagen“, statt auf den Gastgeber zu warten. Die App schickt das JWT nur beim Start über den Anmelde-Link mit, nicht beim erneuten Beitreten aus der Liste.
- **Jigasi ohne G.722 (seit Update 17.11. auf 1.1-422):** Dem Paket fehlt die native `libjng722` (`UnsatisfiedLinkError: no jng722`). Mit G.722 nahm Jigasi an, der Medien-Thread stürzte ab, der Anruf brach ab, und danach beantwortete Jigasi neue Anrufe nur noch mit 180 (bis zum Neustart). Abhilfe (28.11.): cme-web baut `libjng722.so` selbst (Tab Jitsi → „G.722 für Jigasi einrichten“, Quellen in `jigasi_g722/`: JNI-Schicht `jng722.c` und libg722, gemeinfrei). Gebaut wird per SSH mit gcc und den JDK-Headern auf dem Jitsi-Server, abgelegt in `/usr/share/jigasi/lib`. Ein Jigasi-Update entfernt die Datei nicht. Ohne die Bibliothek G.722 auf 0 setzen; der Tab zeigt das an. `/about/health` meldet „GW not ready“, solange `HEALTH_CHECK_SIP_URI` fehlt; das ist harmlos. Jigasi vermittelt nur Audio (Video ist dort experimentell und ohne Umrechnung).
- Am 28.11. trat einmal sporadisch auf, dass ein Anruf in der Konferenz stumm blieb. Jigasi meldete `Failed to create send stream … opus/rtp` auf der SIP-Seite und schickte nur 3 leere Pakete (rtpengine: `in 3 p, 36 b`). Danach liefen vier Anrufe einwandfrei. Tritt es wieder auf, Jigasi neu starten und das Protokoll sichern. `Unable to handle format: LINEAR, 48000` steht bei jedem Anruf im Protokoll und ist harmlos.
- Das Brauerei-Konto `acc-xmpp-1` (jigasi@auth) speichert sein Passwort base64-kodiert. Es muss zu `org.jitsi.jigasi.xmpp.acc.PASS` passen, sonst `SASLError … not-authorized` (angeglichen am 28.11.).
- Jitsi verlangt JWT (`authentication = "token"`), Jigasi muss mit `jigasi@auth.<domain>` in den Raum (`org.jitsi.jigasi.xmpp.acc.*`). Prosodys eigenes Zertifikat war selbstsigniert und abgelaufen (Jigasi: „unable to find valid certification path“), Abhilfe: Let's-Encrypt-Zertifikat über den Renewal-Hook `prosody-cme-web.sh`.

- **Verspätete Abmeldung** (12.12.): Nach einem Push baut die App die Verbindung neu auf (`uag_reset_transp`) und schickt zugleich eine neue Anmeldung und die Abmeldung (`expires=0`) der alten Sitzung. Kam die Abmeldung als zweite durch, war das Gerät bei Kamailio gelöscht: kein INVITE, kein Abbruch-Push, bis zur nächsten Anmeldung nicht erreichbar. `route[REGISTER]` übergeht jetzt Abmeldungen, deren Call-ID nicht die der letzten Anmeldung des Geräts ist (htable `reg`, 30 s).

**APNs**
- Alert-Push mit Topic `de.wiederhol.cmephone`, Kategorie `HELD_CALL`, Aktion `TAKEOVER` („Übernehmen“).
- Für „Halten beendet“ geht ein Hintergrund-Push mit `content-available`.
- Bei `BadDeviceToken` wird automatisch die andere Umgebung (sandbox/prod) versucht.

**Ablauf „gehalten → Mitteilung“**
1. `sharedline._track_held` wertet die dialog-NOTIFYs der MOB-Subscriptions aus.
2. Von dort geht es über `notify_held` (phoneapp) und `queue_push` in die Outbox und weiter ans Relay.
3. Auf dem iPhone zeigt `HeldCallNotifications` die Mitteilung. Tippt man auf „Übernehmen“, startet `CallKitProvider.startTakeover` und dann `SIPManager.takeOver`.
4. Auf dem Mac erscheint stattdessen ein Toast in `CallToast.swift` mit „Tink“ als Doppelton. Über Kamailio hat der Mac kein eigenes dialog-Abo, er bekommt `held`/`heldEnd` per Long-Poll `/client/v1/events` (`LobbyWatcher` → `SIPManager.handleHeldEvent`, seit Build 462, getestet 12.12.).

## Bauen und Testen

**Python-Tests:** alle in einem lokalen Container (braucht Docker), ohne Netz:
```
tests/run.sh              # alle
tests/run.sh test_jitsi   # nur eine Datei
```

**Testanlage ohne CME:** `tests/anlage/los.sh` baut Kamailio, Asterisk und cme-web lokal, fährt 56 Abläufe mit Test-Telefonen (S: Klingeln, Halten, Übernehmen, `*8`, Missbrauch, Neustart; A: Leitungen gegen ein simuliertes Amt, `tests/anlage/amt/`; V: Voicemail) und räumt auf. Einzelne: `tests/anlage/los.sh S4 S12`.

**Apps:** `softphone/build.command`
- `ONLY=ios` oder `ONLY=mac` baut nur eine Plattform.
- iOS wird dabei nur kompiliert (ohne `SIGN=1` unsigniert). Aufs Gerät per Xcode (⌘R) oder Product → Archive → TestFlight.
- Build-Nummer = Anzahl der Commits. Uncommittete Builds tragen dieselbe Nummer mit `+` am Hash, also vor dem Testen committen. Die App zeigt sie an (iOS: Startbildschirm unten).
- Der Mac-Build wird immer signiert (`MACSIGN=1`). Unsigniert fehlt die Sandbox, dann sind die Einstellungen in `~/Library/Containers/de.wiederhol.cmephone.mac` nicht sichtbar.
- Der normale Mac-Build startet nur auf diesem Mac (Entwicklerzertifikat, Profil mit einem Gerät). Für andere Macs: `WEITERGABE=1 zsh build.command` → `build/Weitergabe/CMEPhone-<Build>.zip`, mit Developer ID signiert und von Apple beglaubigt, nur Apple-Chip, installiert nichts. Braucht das Zertifikat „Developer ID Application“ und den Schlüsselbund-Eintrag `cmephone` (notarytool).
- Das Skript beendet die laufende Mac-App, installiert sie nach `/Applications/CMEPhone.app` und startet sie neu. Ein Bundle im laufenden Betrieb zu ersetzen bringt die App zum Absturz.

**Windows (`softphone/windows/`, seit 10.12.2026, Branch `windows-app`):** Win32-App in C++ (MSVC) auf derselben C-Schicht `cmesip`, Audio über das baresip-Modul `wasapi`, OpenSSL über vcpkg. Bauen mit `softphone\windows\build.ps1` (liest die Versionen aus `fetch.sh`). Meldet sich wie der Mac über Kamailio an (MOB-Pool, `sipnat=outbound`, `+sip.instance`, SRTP, TLS wenn cme-web es anbietet). Kein APNs: „Gehalten → Übernehmen“ kommt über den Long-Poll `/client/v1/events` (`type` `held`/`heldEnd`, `notify_held` in `phoneapp.py`). `cmesip.c` ist dafür reines C11 ohne Blocks (Threads über libre `thrd/mtx/cnd`); unter Windows ersetzt `cmevideo_stub.c` den Videoteil. Details: `softphone/windows/README.md`.
- Stolpersteine (10.12.): libre nutzt unter Windows `select()` mit `FD_SETSIZE` 64; baresip öffnet je lokaler Adresse und Transport einen Socket („Too many open files“). Deshalb libre mit `/DFD_SETSIZE=1024`, App nur `sip_transports tcp,tls` und `net_af ipv4`.
- Nach dem Ruhezustand sind temporäre IPv6-Adressen weg; baresip kannte nur die vom Start, das Binden scheiterte (10049), danach jede Anmeldung mit „address not available“. `cmesip_network_changed` liest die Adressen jetzt neu ein (gilt auch für Mac/iOS).
- Infobereich mit `NOTIFYICON_VERSION_4`: Menü nur auf `WM_CONTEXTMENU` öffnen, nicht zusätzlich auf `WM_RBUTTONUP` (sonst verschachtelt, „Beenden“ kam nicht an).
- Patches mit `core.autocrlf=true` kommen mit CRLF an; `patches/.gitattributes` (`eol=lf`), `build.ps1` wandelt zusätzlich um.

**baresip (`softphone/third_party/`):** `fetch.sh` lädt re, baresip, libg722, opus und OpenSSL 3.5.9 (statisch, für TLS) mit festen Commits und spielt `patches/` ein. `build.sh` baut daraus `build/CMESIP.xcframework`. `build.command` startet beides selbst, wenn das Framework fehlt oder `cmesip/` bzw. `patches/` neuer sind. Test der C-Schicht: `zsh third_party/tests/run_call_test.sh`. Mit TCP steht im Contact der Port der Verbindung, nicht 5060. CME stellt Anrufe trotzdem zu, über die bestehende Verbindung (getestet 27.11.).

**iOS-Eigenheiten mit baresip:**
- Wählen nach dem Ruhezustand: Die Verbindung der Anmeldung ist tot, `ua_connect` scheitert sofort mit EPIPE, der Anruf war gleich weg. `do_dial` baut die Verbindungen dann neu auf und wählt einmal erneut (14.12.). Test: `zsh third_party/tests/run_dead_conn_test.sh`.
- Das reichte nicht (14.12.): Ist der Server neu gestartet worden, klappt das Senden noch, und erst danach kommt das RST. libre meldet das dem Anruf nicht, er hing ohne Klingeln. „Neu anmelden“ schrieb ebenfalls in die tote Verbindung („Broken pipe“, erst nach 5 s heilte es). iOS wählt deshalb ohne laufendes Gespräch immer über eine frische Verbindung und meldet sich auch darüber neu an (`cmesip_reset_transports`). Test: `zsh third_party/tests/run_stale_conn_test.sh`. Auf dem iPhone SE mit Build 491 gewählt (14.12.): neue Verbindung, dann INVITE.
- CallKit gibt die Audio-Sitzung erst nach dem Annehmen frei. baresip startet den Ton vorher, iOS lehnt das ab (`'!pri'`). Bei didActivate baut `cmesip_audio_session(true)` den Ton per `audio_update` neu auf.
- Jede Anmeldung lässt Kamailio (tsilo) das INVITE erneut zustellen. Ein zweites INVITE mit bekannter Call-ID lehnt cmesip mit 482 ab, ein zweiter Push zum selben Anruf meldet nicht erneut an.
- Feste `+sip.instance` (UserDefaults `sipInstanceUUID`), damit Kamailio die Anmeldung des Geräts ersetzt.
- Protokoll live vom angeschlossenen iPhone: `xcrun devicectl device process launch --device <UDID> --terminate-existing --console de.wiederhol.cmephone` (mit `DEVELOPER_DIR` auf Xcode).

**Bildschirm teilen (Mac, 29.11., Builds 398–409):** `ScreenShare.swift`, `ShareBar.swift`, `WindowPicker.swift`. Menü Fenster/Bildschirm. Fenster über eigene Übersicht (SCShareableContent, braucht Freigabe „Bildschirmaufnahme“), weil der Systemdialog SCContentSharingPicker bei der Menüleisten-App den Klick auf ein Fenster als Abbruch meldete. Bildschirm ohne Dialog (der unter der Maus, eigene Fenster ausgenommen). Leiste oben oder Videofenster rechts unten (einstellbar). Weitere Anrufe gehen beim Teilen ohne Anzeige an die Voicemail (sonst 486). Beendet macOS die Aufnahme, schaltet die App auf die Kamera zurück. Ein bestimmtes Fenster einer fremden App nach vorn holen geht in der Sandbox nicht (nur die App). Kein re-INVITE beim Umschalten, wenn Video schon sendrecv ist (die CME beantwortete es mit Webex nicht und legte auf). Kamera ohne Bild nach 3 s: Sitzung neu starten.

**Video und Threads (28.11., Builds 363–375):**
- Der Hauptthread wartet bei `cmesip_*`-Aufrufen auf den baresip-Thread (`run()`). Alles, was im baresip-Thread den Hauptthread braucht, hängt dann beide auf. Deshalb laufen `accept`/`terminate` im SIPManager auf einer Hintergrund-Queue, und `AVCaptureDeviceRotationCoordinator` wird per `dispatch_async` auf dem Hauptthread angelegt und abgebaut.
- `startRunning`/`stopRunning` der Kamera laufen auf einer eigenen Queue (`cam_session_queue`). Synchron hielten sie das 200 OK beim Annehmen und das BYE beim Auflegen jeweils ~5 s auf.
- `videnc_format nv12`: baresip wandelte sonst NV12 → YUV420P in einen Puffer, den es nur einmal in der Größe des ersten Bildes anlegt. Nach dem Drehen erschien ein grüner Streifen.
- baresip-Patch: `video_destructor` stoppt zuerst die Kamera (sonst Zugriff auf freigegebene Sperren), `call_dialog_ltag/rtag` für `cmesip_call_tags`.
- Schlüsselbilder mit Webex/Cisco (29.11., Build 395): Beide Seiten fordern sie per SIP-INFO `application/media_control+xml` `picture_fast_update` an, RTCP-PLI/FIR beachtet Webex nicht. cmesip beantwortet ihre INFOs (`sip_info_handler`), der baresip-Patch schickt bei jedem `request_picture_update` zusätzlich ein INFO (`call_send_picup`, höchstens 1/s, aus nach Ablehnung). Über das Mobilnetz ging das erste Schlüsselbild an die private SDP-Adresse, bevor rtpengine die echte Adresse gelernt hatte; ohne das INFO kam danach keins mehr, das iPhone zeigte kein Bild. Achtung: Ein unbeantwortetes INFO (Timeout) beendet in libre das ganze Gespräch.
- Die Video-Layer können nur in einer Ansicht hängen. Im Vollbild zeigt die Gesprächskarte einen Platzhalter, sonst holen sich beide den Layer bei jedem Neuzeichnen gegenseitig (Bild fror ein, App wurde beendet). Seit Build 390 besitzt immer die zuletzt erzeugte `VideoLayerHostView` den Layer und gibt ihn beim Abbau an die vorige zurück (sonst hing die App beim Verkleinern aus dem Vollbild).

**Swift-Stolperstein:** linphonesw hat eine eigene Klasse `Range`, die das Swift-`Range` überdeckt. Deshalb im Code `Swift.Range` schreiben.

## Offene Punkte

- [x] iOS nach Push (29.11., Build 387): Nach dem Ruhezustand waren baresips eigene DNS-UDP-Sockets tot (`recv(): Socket is not connected`). War der DNS-Cache für das Gateway abgelaufen, scheiterte jede Anmeldung nach dem Push mit „Broken pipe“, das INVITE kam nie an, Annehmen per Wischen ging ins Leere. Abhilfe: `dns_getaddrinfo yes` (Resolver des Systems). Pushes über `apns.dev` (Xcode-Build) kamen teils ~8 s verspätet, mit TestFlight vergleichen.
- [ ] Kamailio hält veraltete Contacts derselben Geräte (iPad Builds 359/361/375, andere `+sip.instance` nach Neuinstallation) mit toten TLS-Verbindungen. Harmlos, nur `tcp_send failed` im Protokoll.
- [ ] Übernehmen eines Webex-Gesprächs (Adresse) Mac → iPhone (29.11.): geht ab Build 422 (Kamailio leitet INVITE mit Replaces an eine Adresse über das *9-Kürzel zur CME). Die CME antwortet mit `m=video 0` aus dem gehaltenen Gespräch; Build 424 fordert Video 1,5 s nach dem Aufbau selbst nach. Noch testen. iPad und Vision Pro laufen noch mit Build 397.
- [ ] Webex: Rückruf an `thomas@sip-gw.wiederhol.de` testen; entscheiden, ob Name (zwei Einträge) oder `w-dsl.net` ohne Namen.

- [x] Kamailio + rtpengine statt Flexisip (27.11.): Anmeldung, Push, ein- und ausgehend, SRTP zu iOS, Halten und Übernehmen iPhone ↔ Mac ↔ 8845 getestet.
- [x] Mac-App auf baresip (27.11., Build 311): ein- und ausgehend, Halten, Übernehmen, Voicemail per 302 getestet. Noch ohne Video und lokale Aufnahme.
- [x] iOS-App auf baresip (27.11., Build 316): Push, ein- und ausgehend, SRTP, Halten, Übernehmen, lokale Aufnahme getestet.
- [x] TLS in den Apps (27.11., Build 324): OpenSSL in libre/baresip, iOS über TLS 5061. Im Anruftest der C-Schicht geprüft, auf dem iPhone noch nicht.
- [ ] Video (27.11., Build 324): H.264 (packetization-mode=1) und H.265 über VideoToolbox in `cmesip/cmevideo.m`, Kamera `cmecam`, Anzeige `cmedisp` → `VideoRenderer.swift`. Anruftest App↔App geht in beide Richtungen. Offen: Test auf Geräten, mit 8845/CME (Pools brauchen evtl. `video`), Video erst im Gespräch zuschalten (geht nur, wenn beim Wählen Video an war), Eingehend meldet CallKit seit Build 391 Video (Kamailio `video=1` im Push bei `m=video` im Angebot der CME), iOS holt die App dann nach dem Annehmen auf dem Sperrbildschirm nach vorn (getestet 29.11.).
- [ ] Zugang von außen: eingerichtet am 27.11. (Portweiterleitungen, SRV `_sips._tcp`, auf der CME trusted 192.168.1.110, `voice class uri KAMAILIOEXT`, dial-peer 5066). OPTIONS über TCP und TLS an die öffentliche IP gibt 200, das Zertifikat ist von Let's Encrypt. Ein Anruf aus dem Internet ist noch nicht getestet. App-Store-Frage ist mit baresip (BSD) entschärft.
- [x] sipgate-Dial-Peers 1/2 mit `media-class 8999` (27.11.), der cme-recorder sieht jetzt auch sipgate-Gespräche.
- [x] `flexisip/` und das Flexisip-Image entfernt (27.11.). Der Dateiname `flexisip-passwd` bleibt (cme-web schreibt, Kamailio liest).
- [ ] Testen nach Deploy des push-relay: Annehmen am iPhone und kein Weiterklingeln nach Annahme am Mac. Ursache war, dass der Relay die Call-ID im VoIP-Push auf die oberste Ebene legte. liblinphone sucht sie wie bei Flexisip in `aps` (`relay.voip_payload`). Ohne sie legt liblinphone einen zweiten Anruf an. Annehmen beendete dann den echten (603 Decline), der Push-Anruf klingelte ~10 s nach.
- [ ] Aufräumen: Testkonfiguration auf der CME, veraltete Swift-APIs, Passwörter erneuern, die im Chat standen.
- [ ] Windows-App (10.12.2026, Branch `windows-app`): baut mit `build.ps1`, Anmeldung über TLS, Anrufe ein- und ausgehend und Halten getestet. Offen: Übernehmen am PC (braucht die `held`-Ereignisse aus `phoneapp.py` auf docker01), Mac und iOS mit dem umgestellten `cmesip.c` (ohne Blocks, Adressen neu einlesen bei Netzwechsel) neu bauen und `third_party/tests/run_call_test.sh` laufen lassen.
- [ ] Entscheidung App Store / Android / Windows. liblinphone ist GPLv3 bzw. proprietär lizenziert, was für den App Store ein Problem ist. Optionen: Lizenzpreis bei Belledonne anfragen oder auf baresip (BSD) wechseln.
