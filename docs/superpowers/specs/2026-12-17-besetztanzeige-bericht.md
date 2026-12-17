# Besetztanzeige mit Kalender – Bericht (17.12.)

Entstanden im Zweig `besetztanzeige` (ab `main` 3456612); gilt ab dem Merge in `main`, noch nicht ausgerollt. Entwurf: `2026-12-16-blf-chat-domains-design.md`, Schritt 2. Plan: `docs/superpowers/plans/2026-12-16-besetztanzeige.md`. Die Commits 2e84d26 (PCMU vor PCMA) und 9c0e3dd (Cisco-Kurzwahl) stammen vom Nutzer und gehören nicht dazu.

## Was gebaut ist

- **Kern** (`praesenz.py`): Zustand je Anschlussnummer aus Kanälen (Quelle, Kennung, Zustand) und Terminen. Zustände `frei`, `klingelt`, `spricht`, `gehalten`, `termin`, `unbekannt`; Vorrang `spricht` > `gehalten` > `klingelt` > `termin` > `frei`. Dokumente: Auswahl und Reihenfolge je App-Nummer, „unsichtbar“, Verborgen/fest unsichtbar (Administrator), Kalenderquellen je Nummer.
- **Ohne Quelle nie „frei“:** Gespräche zählen erst, wenn eine Gesprächsquelle (`ami`, `cme`) gemeldet hat, dass sie liefert. Sonst, bei unsichtbar und bei Abo-Fehlern: `unbekannt`. Ein Termin zählt trotzdem (`termin`), unsichtbar zeigt immer `unbekannt`.
- **AMI** (`praesenz_ami.py`, ohne CME): Zuordnung über `UserEvent AnlageNr` (`[anschluss]`), Rückfall `CallerIDNum`. Bestand über `CoreShowChannels` nach jeder (Wieder-)Verbindung; `ami.py` meldet den Verlust als `CMEVerbindungVerloren`. Heranholen `**<Nummer>` (`[von-geraet]`, `app_directed_pickup`, `PICKUPMARK`), mit `ANLAGE_NR`-Prüfung gegen Anrufer von draußen.
- **Kamailio** (`route[GESPRAECH_MELDEN]`, `WITH_EXT`): NOTIFY `x-cme-gespraech` bei Beginn und Ende von Gesprächen an Adressen; nur additive Quelle. Mit CME ändert sich `kamailio.cfg` nur um diese Route und ihre Aufrufe.
- **CME** (`sharedline.beobachten`, `parse_presence`): presence-Abos je DN, Erneuerung wie bei den dialog-Abos. Sonde `tools/cme_praesenz_probe.py`.
- **Kalender** (`kalender.py`): ICS und CalDAV, Abruf alle 300 s mit Versatz, Gesamtfrist 15 s, 20 MB Grenze, höchstens 5 Quellen je Nummer. Nur „bis HH:MM“ wird gespeichert; Links und Kennwörter verschlüsselt (`geheim.Geheim`).
- **Schnittstellen** (`praesenz_web.py`): `GET /client/v1/praesenz`, `PUT …/auswahl`, `PUT …/unsichtbar`; `/api/praesenz/mein…` (Benutzer), `/api/praesenz/admin…`. Karte auf der Benutzerseite, Karte im Tab Benutzer.
- **Long-Poll:** `/client/v1/events?praesenz=<Stand>`, Antwort immer mit Feld `praesenz`; eigener Zähler, der Ereignispuffer bekommt keine Präsenz. Ohne Parameter wie vorher.
- **Apps:** Mac Reiter „Kollegen“ im Menüfenster, iOS Tab Kollegen (Einstellungen im Sheet), Windows eigenes Fenster über das Infobereich-Menü.

## Was die echte CME liefert (Probe 17.12., 8845, Testanruf)

- SUBSCRIBE `Event: presence` an die DN: **202 Accepted**; Antwort und alle NOTIFYs von **192.168.2.4:5060**, nicht von der CME-IP. Zuordnung deshalb über Call-ID und Tags (Ruling M).
- Nur zwei Inhalte: Open (frei) und Open mit `e:activities/e:on-the-phone` (spricht; Namensraum rpid, Präfix wechselt). Fixtures `tests/daten/cme-presence/{frei,spricht}.xml`.
- **Klingeln:** ein NOTIFY mit unverändertem Open, also kein „klingelt“. **Halten/Fortsetzen:** kein NOTIFY, bleibt „spricht“. Auflegen: Open. Closed (= nicht angemeldet) ist `unbekannt`, nicht frei.
- Mit CME gibt es damit nur `frei` und `spricht` (Ruling L); `klingelt` und `gehalten` wären nur über dialog-Abos möglich. `allow watch` an allen DNs ist seit 16.12. gesetzt, an der CME wurde nichts geändert.

## Entscheidungen und Funde im Verlauf

- Gesprächsquellen gelten erst nach `quelle_status(q, True)` (Ruling D); Kamailio ist keine Gesprächsquelle (Ruling K).
- CME-Abo ohne Zustand (403, 404, Zeitüberschreitung, `terminated`, Closed, unlesbar) ist `unbekannt`; `terminated` abonniert sofort neu; `unbekannt` bleibt nach Rückkehr der Quelle (Fix-Runden 1 und 2 von Aufgabe 8, vorher zeigte die DN `frei`).
- **Asterisk:** Der Kanal des Anrufers entsteht gleich im Zustand Ring (4) ohne Newstate; erst `Newchannel` mit ChannelState 4 macht ihn `spricht` (P1 rot, Fix ca5e244).
- **Kalenderabruf:** Die Gesamtfrist griff zuerst nicht gegen tröpfelnde Server (HTTP, dann HTTPS, dann Proxy); jetzt schließt ein Wächter den Socket. Drei Fix-Runden.
- **Long-Poll:** Ein fehlschlagendes `laden()` ließ den Mac in eine Heißlaufschleife laufen (sofortige Antwort bei `praesenz=-1`); die Windows-App hatte im alten Pfad bei `last == 0` eine Dauerabfrage. Beides behoben: 2 s Pause bei sofortiger leerer Antwort, Stand unabhängig vom Erfolg des Ladens.
- **Heranholen:** `**<n>` mit `Gosub(anrufer)` und `ANLAGE_NR`-Prüfung zusätzlich zum Plan (Ruling I), sonst käme ein REFER von draußen mit `**21` durch.
- **Berechtigungen:** App-Endpunkte gelten für jede Nummer mit dem gemeinsamen App-Schlüssel (Ruling H, wie `events`/`held`); Administratoren dürfen jede Nummer ändern (Ruling B); höchstens 5 Kalender je Nummer (F); Fehlertexte zu internen Zielen bleiben (G, ein Benutzer kann interne https-Ziele sondieren).
- `tests/test_sharedline.py` hatte keinen Runner; `tests/run.sh` führte die Datei bisher ohne Prüfung aus. Jetzt läuft sie, einschließlich der älteren Tests mit `monkeypatch`.

## Tests

- Neue Python-Tests: `test_praesenz`, `test_kalender`, `test_kalender_abruf`, `test_praesenz_api`, `test_praesenz_ami`, dazu Ergänzungen in `test_sharedline`, `test_waehlplan`, `test_kamailio_cfg`. `tests/run.sh` grün (alle 53 Dateien `tests/test_*.py`).
- `kamailio -c` mit und ohne `WITH_EXT`, `ANLAGE=asterisk` und `cme`: viermal ok.
- Testanlage: B1–B7 (vor dem Merge mit main P1–P7 genannt, umbenannt wegen der Abläufe P des Standort-Proxys) einzeln grün (Anruf und Long-Poll, Halten, zwei Geräte, unsichtbar/fest, `**22`, ICS-Kalender, Adressanruf an die Gegenstelle). **Erster voller Lauf 112/113** (D9 einmal rot: kein RTP kurz nach dem Annehmen nach 37 s Klingeln, danach allein zweimal grün; D9 fasst Präsenz nicht an), `OHNE_EXT=1` 5/5.
- Zweiter voller Lauf: 113/113 grün (17.12., einschließlich D9, angenommen nach 37 s, und B1–B7), `OHNE_EXT=1` 5/5, rc 0 (vor dem Merge).
- Builds: Mac 712 installiert, iOS 714 nur kompiliert. Windows: nicht gebaut (kein Windows-Rechner mit MSVC erreichbar, Ruling Q); `kollegen_logik.h` wurde mit clang++ gebaut und getestet, der Rest nur per Review.

## Grenzen

- Mit CME nur `frei`/`spricht`; kein Heranholen (die CME hat kein gerichtetes Heranholen eingerichtet).
- Ein Gespräch, das beim Ausfall einer Quelle gelöscht wurde, zeigt nach der Rückkehr `frei` bis zur nächsten NOTIFY; der Bestand zeigt gehaltene Gespräche als `spricht` bis zum nächsten Hold-Ereignis.
- Fehlt das BYE oder startet Kamailio neu, bleibt ein Adressgespräch bis zu 8 h `spricht`.
- `Newchannel(4)` ordnet per CallerIDNum zu: Ein Trunk- oder Local-Kanal mit der Nummer eines Anschlusses als Anrufer setzt sie bis Hangup auf `spricht` (Abhilfe: Kanalname `PJSIP/<anschluss>-`).
- Neue Anschlüsse erscheinen erst nach bis zu 60 s in der Liste.
- Kein Push für Präsenz; Anzeige nur bei geöffneter Liste. Ein Gerät kann mit dem App-Schlüssel Auswahl und „unsichtbar“ fremder Nummern setzen.
- Offene kleinere Punkte aus den Reviews (Auswahl): `einstellungen()` gibt das Kalender-Objekt ohne Kopie zurück; PUT `/mein` nicht atomar; App-Auswahl legt Einträge für nicht existierende Nummern an; Quellen-POST blockiert einen Waitress-Thread bis 15 s; Fax-Abfrage (5 s) zeichnet die Karte neu, Eingaben gehen verloren; Mac/iOS: `laden()` mit `guard !laedt` kann das Nachladen überspringen, `.yellow` schwach lesbar, Übernehmen-Karte bei gewähltem Tab Kollegen erst nach Wechsel sichtbar, `/me` von unterwegs nicht erreichbar; Windows: `since` bleibt bei `last == 0` 0 (2-s-Takt statt Long-Poll bis zum ersten Ereignis), Aktiv-Wechsel erst nach dem laufenden 25-s-Poll.

## Schalter und Korrekturen aus der Gesamtprüfung

- **`PRAESENZ_CME`** (Umgebung von cme-web, Standard an): `0` (auch `nein`, `aus`) = keine presence-Abos an die CME; Kollegen mit CME zeigen dann `unbekannt` (außer Terminen; Kamailio zählt nicht als Gesprächsquelle). In den Compose-Dateien nicht eingetragen (dort stehen keine vergleichbaren Schalter); bei Bedarf in der Umgebung des Stacks setzen. Die presence-Abos hängen zusätzlich am Schalter „enabled“ der Shared Line: Ist die Shared Line aus, gibt es keine Abos und mit CME überall `unbekannt`.
- Die Anschlussliste (`Praesenz._nummern`) liest nach Ablauf von 60 s in einem Hintergrundfaden neu, nie unter dem globalen Lock und nie im Empfangsfaden der Shared Line; bis dahin gilt der alte Stand. Der Zeitstempel wird beim Anstoßen gesetzt, ein Fehler wird frühestens nach 60 s wiederholt (eine Warnung je Intervall). Nur das allererste Lesen läuft gleich.
- Kalender-Umleitungen werden nicht automatisch befolgt: höchstens 3, jede Station mit der Prüfung der Start-URL (Schema, Host; `http` nur mit `KALENDER_HTTP_ERLAUBT=1`), nie von https auf http; beim Wechsel auf einen anderen Host gehen die Zugangsdaten nicht mit.

## Nicht geprüft

- **Handtests der Apps gegen docker01:** warten auf das Ausrollen (Mac-UI nur gebaut, iPhone-Installation und Handtest durch den Nutzer, Windows ungebaut). Die Prüfliste steht in den Berichten zu Aufgabe 10 bis 12.
- **Echte CME nur mit der Sonde**, nicht der fertige cme-web-Code gegen die CME (`sharedline.beobachten` nur gegen eine Fake-CME).
- Echte Leitung und Geräte; CalDAV und ICS über https nur per Unit-Test (Testanlage: ICS über HTTP mit `KALENDER_HTTP_ERLAUBT=1`, **nur dort erlaubt**).
- Karten im Browser: Benutzerseite und Tab Benutzer nur mit der CME-Demo gesehen, ohne CME im Tab Benutzer nicht.
- Heranholen gibt es nur ohne CME; Pickup ist gegen echtes Asterisk in der Testanlage bestätigt (P5), nicht mit Tischtelefonen.
- Webex-/Adressanruf an die eigene Adresse mit CME (nicht getestet, braucht kein Gespräch zu stören).
- Heranholen mit Tischtelefonen (nur Asterisk-Pickup in der Testanlage).
- Gesamtprüfung und Korrekturen (17.12.): presence-Abos an die CME mit dem Contact der Sonde (`sip:cme-web@<host>:<port>`), nicht dem der Shared-Line-Teilnehmer; der fertige Code gegen die echte CME bleibt trotzdem ungeprüft, der erste Deploy gehört in eine ruhige Zeit (Prüfliste: `show presence subscription summary`, Halten am 8845, Übernehmen in der App, kein `Fork Leg`).

## Beim Ausrollen

- Merge: erst Image-Build abwarten, dann „Pull and redeploy“; Portainer baut den Stack neu, laufende Gespräche brechen ab. `app_directed_pickup` steht in `asterisk/etc-anlage/modules.conf` (nur Anlage ohne CME); `icalendar`, `recurring-ical-events` und `tzdata` kommen über `requirements.txt` ins cme-web-Image.
- Der CME-Stack (`cmeconfig`, `docker-compose.traefik.yml`): Compose-Dateien und Workflows sind nicht geändert; `KALENDER_HTTP_ERLAUBT` steht nur in `tests/anlage/docker-compose.test.yml`.
