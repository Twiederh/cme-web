# KI-Empfang – Design

Stand 18.12.2026. Ein KI-Assistent nimmt Anrufe auf einer eigenen Rufnummer an, fragt, wen der Anrufer sprechen
will (Thomas oder Petra), prüft, ob die Person verfügbar ist, und stellt durch, leitet mit Ankündigung an die App
(„Handy“) weiter oder nimmt eine Nachricht auf. Erste konkrete Anwendung der Idee aus
`2026-12-16-ki-anschluss-design.md`, aber **im CME-Betrieb** und mit **eigenem Agenten**.

## Zweck

Anrufer sollen Thomas und Petra erreichen, ohne dass die Telefone in jedem Termin oder bei Abwesenheit klingeln.
Wer unterwegs ist, bekommt den Anruf aufs iPhone (CME-Phone-App) und erfährt vorher, wer anruft und warum.

## Ablauf, wie ihn der Anrufer erlebt

1. Anruf auf **+49 6187 4191280** (neu, im eigenen Block, auf der CME noch frei).
2. **Nummer auf der Liste** (Ziel je Eintrag: Thomas/Petra, zu Hause/Handy): Der Assistent sagt kurz „Einen Moment,
   ich verbinde mit Thomas“ und stellt durch, ohne Termin oder Zuhause zu prüfen. Nachts nur mit Haken
   „auch nachts“ (Standard aus).
3. **Nachts** (einstellbar von–bis, getrennt für Werktag und Wochenende, Schalter „nachts direkt Voicemail“):
   „Wir sind gerade nicht erreichbar. Für wen ist die Nachricht, Thomas oder Petra?“ → Postfach der Person.
4. **Sonst**: „Hallo, willkommen bei den Wiederholds. Hier spricht der digitale Assistent. Wen möchten Sie
   sprechen?“ (Hinweis auf KI: EU AI Act Art. 50). Unklare Antwort („egal“, anderer Name, Stille): einmal
   nachfragen, dann Nachricht.
5. **Verfügbar** = zu Hause laut Home Assistant **und** kein Termin laut Kalender (Besetztanzeige): Die
   Tischtelefone der Person klingeln (nicht die App). Dem Anrufer wird nie gesagt, warum jemand nicht erreichbar
   ist (kein Termin, keine Abwesenheit).
6. **Nicht verfügbar oder niemand nimmt ab**: Der Anrufer wählt „Nachricht hinterlassen“ oder „aufs Handy“.
7. **Handy**: Die App der Person klingelt. Mit „Ankündigen“ (Einstellung je Person) fragt der Assistent vorher
   nach Name und Anliegen; wer annimmt, hört „Anruf von Herrn Müller wegen der Heizung – annehmen mit 1 oder ja“,
   dann wird verbunden. Ablehnen, keine Antwort (30 s) oder niemand nimmt ab → „… kann gerade nicht, Sie können eine
   Nachricht hinterlassen“ → Postfach.

## Ziele

1. Ablauf oben für -1280, Thomas (DN 2, +49 6187 4191286; Tischtelefone Pools 1, 4, 6, 11, Apps MOB-Pools 7
   `MOB4961874191283` und 9 `MOB4961874191286`, beide an DN 2, laut `show running-config` vom 18.12.) und Petra
   (DN 11, +49 6187 4191282; bisher keine App). Je Person stehen DN, Postfach und Apps (über die DN) in der
   Einstellung.
2. Einstellungen in cme-web, eigener Tab „KI-Empfang“ (Vorgabe Thomas: eigene Tabs statt Karten).
3. Sprachmodell wählbar: OpenAI Realtime (Standard) oder Google Gemini Live; Thomas entscheidet nach Probeanrufen.
4. Petra bekommt eine CME-Phone-App (eigener MOB-Pool an DN 11).
5. Später per Schalter: der Assistent auch vor den normalen Nummern (siehe Phasen).

## Nicht-Ziele

- Kein Betrieb ohne CME in dieser Fassung (der allgemeine KI-Anschluss bleibt eigener Entwurf).
- Keine fremden Agenten, keine REST/MCP-Schnittstelle nach außen, der Agent ruft nicht selbst an.
- Keine Anrufliste, kein Mitschnitt, keine Abschrift des Gesprächs mit dem Assistenten.
- Keine Weiterleitung an echte Mobilfunknummern (nur die App).

## Anti-Ziele (Fehlschlag, auch wenn es technisch läuft)

- Das Sprachmodell entscheidet, wer durchgestellt wird. **Liste, Nacht, Verfügbarkeit und Ziele entscheidet der
  Code**, das Modell führt nur das Gespräch und ruft Werkzeuge auf.
- Der Anrufer hängt in Stille, wenn der Agent, OpenAI/Google oder Home Assistant ausfällt.
- Termin-Inhalte oder „ist nicht zu Hause“ werden dem Anrufer verraten.
- Ein Anruf kommt über den Assistenten nach draußen (Weiterleitung, 110, beliebige Nummern).
- Inhalte (Anliegen, Namen, Ton) landen im Protokoll.
- Bestehende Nummern, Voicemail, Menüs oder `kamailio.cfg` ändern ihr Verhalten, solange der KI-Empfang aus ist.

## Ansätze

| | Weg | Abwägung |
|---|---|---|
| **A** | **Sprachmodell für Echtzeit mit Ton (OpenAI Realtime / Gemini Live)** | 0,5–1 s Antwortzeit, natürliches Deutsch, Unterbrechen; Ton geht an den Anbieter; einige Cent je Anruf |
| B | Kette Spracherkennung + Textmodell + Sprachausgabe (Pipecat mit Deepgram, Claude, ElevenLabs) | Bausteine frei, aber 1–1,5 s Pause je Antwort, drei Anbieter |
| C | Weitgehend im Haus (Vosk, Piper lokal, nur Text in die Cloud) | Ton bleibt zu Hause, aber Vosk versteht freie Sätze (Anliegen) schlecht, whisper auf docker01 zu langsam, Piper hörbar künstlich |

Thomas hat **A** gewählt (18.12.). Zwischen OpenAI und Google wird nicht vorab entschieden: Der Agent wird mit
**Pipecat** gebaut, das beide Modelle, das Twilio-Format und die Umrechnung des Tons mitbringt; das Modell ist eine
Einstellung, Standard **OpenAI** (nimmt μ-law 8 kHz ohne Umrechnung). Ein Wechsel auf B wäre später nur ein
anderer Agent. Eine Variante ganz ohne KI (Ansagemenü mit Namenserkennung) hat Thomas verworfen.

Grob geschätzte Kosten: OpenAI 6–11 ct/min (mini 2–5), Gemini 2–3 ct/min; bei Google nur bezahlter Tarif (im
kostenlosen nutzt Google die Daten zum Training).

## Aufbau

```
Anrufer ─ Anbieter ─ CME ─(Dial-Peer -1280)─ Asterisk (cme-voicemail) ─ Stasis ─ ARI ─ ki-empfang ═ws═ ki-agent ═wss═ OpenAI/Google
                       ▲                         │                                   │
                       └── Dial(-1286@cme) ──────┤                                   ├─ cme-web: Liste, Nacht, Kalender, Postfächer
                                                 └── Dial(App über Kamailio) ─ Kamailio ─ Push ─ App
                                                                                     └─ Home Assistant (REST): zu Hause?
```

### CME (nach Freigabe von Thomas, per Knopf aus cme-web wie bei „Leitungen vor der CME“)

- Eingehender Weg für +4961874191280 zu Asterisk (cme-voicemail), wie heute die Menü- und Faxnummern
  (`[cme-numbers]` in `extensions_cme.conf`, Dial-Peer zu Asterisk). Die Vorschau zeigt die Befehle; ausgeführt wird
  erst nach Bestätigung.
- **Keine Aufzeichnung für -1280** (Entscheidung Thomas 18.12.), auch nicht nach dem Durchstellen: eigener
  eingehender Dial-Peer für -1280 ohne `media-class` (vor dem des Anbieters), und `cme-recnotice` lässt -1280 aus
  wie die Faxnummern (`recording.py`), damit der Anrufer keinen Aufzeichnungshinweis vor der Begrüßung hört.
- MOB-Pool für Petras App an DN 11 (über die vorhandene Geräteverwaltung von cme-web, `voice-class codec 3`).

### Asterisk (CME-Stack, Container `cme-voicemail`)

- Module: `res_ari`, `res_ari_channels`, `res_ari_bridges`, `res_ari_events`, `res_ari_playbacks`, `res_stasis`,
  `res_stasis_answer`, `res_stasis_playback`, `chan_rtp` (External Media), `bridge_simple`/`bridge_softmix`;
  `res_http_websocket` ist schon geladen, `http.conf` neu, nur im Docker-Netz, kein Port nach außen. `ari.conf`
  mit Kennwort aus der Umgebung (`ARI_PASS`), geschrieben vom Entrypoint.
- `[cme-numbers]` bekommt bei eingeschaltetem KI-Empfang eine Zeile für -1280 im Format, in dem die CME sie
  schickt (Dial-Peer zu Asterisk ohne Übersetzung, also E.164 wie die DNs; beim Bau per Testanruf und
  `show voip trace` bestätigen), `Goto(ki-empfang,s,1)`;
  Kontext `[ki-empfang]`: `Stasis(ki-empfang)`, danach Rückfall (siehe unten). Ohne KI-Empfang ändert sich die
  Datei nicht (Fixture wie bei den Menüs).
- RTP: Asterisk veröffentlicht 10000–10049; je Gespräch Anrufer, External Media und ggf. App/Tischtelefon. Reicht
  für 2 gleichzeitige, bei Bedarf Bereich erweitern (beide Compose-Dateien).
- Durchstellen „zu Hause“: `Dial(PJSIP/<DN-Nummer>@cme)` mit der Rufnummer des Anrufers als Absender.
- Postfach: `VoiceMail(<Schlüssel der Nummer>@default,u)`, Schlüssel wie `vm_key` in cme-web.

### Kamailio

- **„Zu Hause“ ohne App:** Die CME lässt beim Ruf an DN 2 auch die MOB-Pools klingeln. Der Dienst trägt vor dem
  Dial per RPC einen kurzlebigen Eintrag in eine htable (Anrufernummer + Ziel-DN, 60 s); Kamailio lässt in
  `TO_APP` Apps aus, solange der Eintrag passt (kein Push, kein INVITE). *Vorschlag des Entwurfs; ein anderer
  sicherer Weg ist dem Bauenden überlassen*, Bedingung: Normale Anrufe an dieselbe Nummer klingeln weiter auf den
  Apps.
- Asterisk erreicht Kamailio im CME-Betrieb bisher nur über `CONF_PORT` 5068 (Endpunkt `kamailio`, `route[CONF]`
  verlangt `X-CME-Room`). Der Weg zu den Apps braucht einen eigenen Endpunkt in `pjsip.conf` und eine eigene
  Route (eigener Port oder Kopfzeile, nur von Asterisk).
- **„Handy“ nur App:** Asterisk ruft über Kamailio nur die Apps einer Nummer (wie die CME den MOB-Pool ruft,
  mit Push und Warten auf die Anmeldung), erkannt an Quelle Asterisk und einer eigenen Kopfzeile; nie zur CME,
  nie nach draußen. Die App zeigt den ursprünglichen Anrufer. **Das Gespräch läuft an der CME vorbei**
  (Entscheidung Thomas 18.12.): kein Halten/Übernehmen auf der Shared Line, keine Mitteilung „Übernehmen“, kein
  Eintrag in der Anrufliste der CME. Halten in der App geht gegen Asterisk (Wartemusik).
- Mit ausgeschaltetem KI-Empfang ist `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`);
  die neuen Teile hinter `#!ifdef WITH_KI`.

### Dienst `ki-empfang` (im Prozess von cme-web, *Entscheidung des Entwurfs*)

Läuft wie `halten.py` als Faden in cme-web, weil Besetztanzeige (`praesenz`), Telefonbuch, Postfächer und
Einstellungen nur dort leben; keine neue interne Schnittstelle nötig.

- Hält die ARI-Verbindung, entscheidet den Ablauf **vor** dem Agenten: Liste und Nacht aus cme-web, Höchstzahl
  gleichzeitiger Gespräche (Standard 2).
- Startet für normale Anrufe und nachts eine Sitzung beim Agenten, External Media ⇄ WebSocket im
  Twilio-Media-Streams-Format (wie im KI-Anschluss-Entwurf: `connected`, `start` mit `customParameters`, `media`,
  `mark`, `clear`, `stop`; Takt und Unterbrechen dort beschrieben). `customParameters`: `modus`
  (`normal`/`nacht`), `from`, `fromName` (Telefonbuch).
- Führt die Werkzeuge des Agenten aus (über `cme.*`-Nachrichten auf derselben Verbindung, Antwort `cme.ergebnis`):
  - `verfuegbar(person)` → `ja`/`nein`. Termin aus der Besetztanzeige (`praesenz.zustand`, `termin`; `spricht`,
    zählt als nicht verfügbar; `klingelt`/`gehalten` gibt es im CME-Betrieb nicht, `unbekannt` (keine
    Gesprächsquelle) zählt wie frei, ein Termin trotzdem), Zuhause aus Home Assistant. Nichts weiter geht an das Modell.
  - `zu_hause(person)` → Tischtelefone 30 s; nicht angenommen → `ok:false`, Anrufer zurück zum Agenten.
  - `handy(person, ansage)` → Anrufer hört Wartemusik, App klingelt 30 s; mit Ankündigung spielt der Dienst nach
    dem Annehmen den Text per Piper und wartet bis 10 s auf Taste 1 (bzw. „ja“ über den Dienst `sprache`, wenn
    vorhanden); verbunden → Agent bekommt `stop`; sonst `ok:false`.
  - `nachricht(person)` → Postfach, Agent bekommt `stop`.
  - Personen nur `thomas`/`petra` (aus der Einstellung), Ziele nur deren DN und Apps. Alles andere → Fehler.
- Höchstdauer des Gesprächs mit dem Assistenten 5 min, dann Postfach der zuletzt genannten Person bzw. Rückfall.
- Protokoll: Call-ID, Ablauf (`liste`, `nacht`, `verfuegbar=nein`, `handy angenommen` …), Dauer. Kein Ton, kein
  Anliegen, keine Namen von Anrufern.

### Dienst `ki-agent` (aus dem cme-web-Image, Pipecat)

- WebSocket-Server im Docker-Netz (unverschlüsselt erlaubt, nur intern; anders als im KI-Anschluss-Entwurf, der
  `wss://` nach draußen verlangt).
- Pipecat-Pipeline: Twilio-Serializer → OpenAI Realtime bzw. Gemini Live → zurück. Werkzeuge wie oben, die
  Ausführung schickt er als `cme.*` an `ki-empfang`.
- Anweisung an das Modell (deutsch, kurz, siezt, keine Auskünfte über Termine/Abwesenheit, keine anderen Themen,
  keine Versprechen; im Modus `nacht` nur das Werkzeug `nachricht`). Text in der Einstellung änderbar, mit
  Standardtext.
- Begrüßung spricht das Modell selbst (eine Stimme durchgehend). `ki-empfang` nimmt erst an, wenn der Agent
  bereit ist (Klingeln bis höchstens 3 s).

### Einstellungen (Tab „KI-Empfang“, nur CME-Betrieb)

An/aus, Rufnummer (-1280), Modell (OpenAI/Gemini, Modell-ID, Stimme), API-Schlüssel (verschlüsselt mit
`geheim.Geheim`, nur „gesetzt“ in der API), Home Assistant (URL, Token verschlüsselt, je Person die Entität, z. B.
`person.thomas`, „zu Hause“ = Zustand `home`), Personen (Name, DN, Postfach, Ankündigen an/aus), Liste der Nummern
(Nummer, Name, Ziel, auch nachts), Nachtzeiten, Begrüßung/Anweisung, Rückfall, Knopf „Probeanruf-Hinweise“ bzw.
Verbindung prüfen (Agent und Modell erreichbar). Vorschlag beim ersten Öffnen: Nummern aus den Übersetzungsregeln
der CME (Thomas Handy, Petra Handy, Mutti), übernommen erst nach Bestätigung. Hinweis im Tab: Der Ton des Gesprächs
mit dem Assistenten geht an OpenAI bzw. Google.

### Rückfall

Agent nicht bereit in 3 s, Modell/Agent bricht ab, Höchstzahl erreicht → Ansage per Piper „Bitte hinterlassen Sie
eine Nachricht“ und Postfach von Thomas (einstellbar: Person). Home Assistant nicht erreichbar → Person gilt als
zu Hause (Kalender zählt weiter). Kalender unbekannt → kein Termin.

## Phasen

1. Neue Nummer -1280 mit dem ganzen Ablauf, Tab, Petras App, Probeanrufe mit beiden Modellen.
2. Schalter „vor die normale Nummer“ (-1286, -1282): Anrufe von draußen an die DN gehen zu Asterisk (Übersetzung
   bzw. Dial-Peer auf der CME); was Asterisk selbst an die DN wählt, klingelt normal (anderer eingehender Weg, keine
   Schleife). Ist „Leitungen vor der CME“ aktiv, kann stattdessen Kamailio je gerufener Nummer entscheiden.

## Tests

- `tests/run.sh`: Entscheidungslogik (Liste, Nacht über Mitternacht, Werktag/Wochenende, verfügbar mit allen
  Zuständen, Ausfälle), Wählplan mit/ohne KI-Empfang (Fixture unverändert), Kamailio-Ausgabe ohne `WITH_KI` gleich,
  Protokoll der Twilio-Nachrichten, Werkzeuge mit unbekannter Person/Ziel abgelehnt.
- Testaufbau im CME-Betrieb (wie `tests/trunk/`: Ersatz-CME als Asterisk, Test-Apps an Kamailio, Attrappe für Home
  Assistant): Ein Test-Agent ohne echtes Modell spricht das Twilio-Format und ruft die Werkzeuge nach Skript auf.
  Abläufe: Liste → durchgestellt, nachts → Postfach, verfügbar → nur Tischtelefone (App klingelt nicht, normaler
  Anruf auf dieselbe Nummer erreicht die App weiter), nicht verfügbar → Handy mit Ankündigung (Taste 1 / keine
  Taste), Postfach, Agent tot → Rückfall, Werkzeug mit fremdem Ziel → abgelehnt, nichts nach draußen.
- Echtes Modell nur von Hand (Probeanrufe), nicht in der Testanlage (kein Internet).

## Dem Bauenden überlassen

ARI-Client (schlank, wie `ami.py`), genaue Pipecat-Version und Klassen, Jitterpuffer, Weg zum Auslassen der Apps
(Bedingungen oben), Feldnamen der Einstellung, Texte der Ansagen, ob `ki-empfang` und `ki-agent` ein Prozess oder
zwei sind (das Twilio-Format dazwischen bleibt).
