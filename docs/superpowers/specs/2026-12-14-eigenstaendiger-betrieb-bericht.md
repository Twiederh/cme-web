# Bericht: Eigenständiger Betrieb ohne CME

Stand 14.12.2026. Zum Plan `docs/superpowers/plans/2026-12-12-eigenstaendiger-betrieb.md`, Teilprojekt 2.

## Ergebnis
**Die Testanlage telefoniert ohne CME über eine echte Leitung in beide Richtungen.** Klingeln, Push, Halten und Übernehmen laufen dabei mit iOS-App, Mac-App und Gigaset N610. Verwaltet wird alles im Tab Anlage von cme-web.

Mit `ANLAGE=cme` (Standard) bleibt alles wie bisher. Auf der Anlage mit CME ist dieser Stand noch nicht geprüft, das folgt nach dem Merge.

## Echte Leitung
Anbieter Deutsche Giganetz, Anmeldung mit Benutzername, UDP. Geprüft am 14.12. mit Mitschnitt auf der Testanlage (192.168.11.111).

| Ablauf | Ergebnis |
|---|---|
| Anmeldung | ok |
| Anruf herein, Push, App nimmt an | ok (iOS-App Build 491) |
| Ton über 2 Minuten | ok, 134 s in beide Richtungen, größte Lücke 0,8 s, vermutlich beim Gerätewechsel |
| G.722 | ok, vom Anbieter bis zur Anlage |
| G.711 | nicht geprüft, der Anbieter wählte immer G.722 |
| Anruf hinaus | ok |
| Absender | ok, draußen erscheint die eingestellte Rufnummer |
| Halten, Übernehmen App ↔ Gigaset | ok, das Gigaset über den Hinweis-Anruf |
| Halten, Übernehmen iOS ↔ Mac | ok |
| `*8` am Gigaset | ok laut Thomas, im Mitschnitt nicht einzeln belegt |
| Auflegen von beiden Seiten | ok |
| Anruf herein nach langer Ruhe | ok, der Anruf erreichte die Anlage nach 2 h 20 min ohne Gespräch |
| Notrufleitung | nur in der Oberfläche und gegen das simulierte Amt geprüft, nie gewählt |

### Was dabei auffiel
- **Gerufene Nummer fehlt:** Der Anbieter nennt bei eingehenden Anrufen nur den Namen des Kontos. Je Leitung einstellbar: „Nur der Kontoname, immer die eine Rufnummer der Leitung“. Eine solche Leitung kann nur eine Rufnummer haben.
- **Name und interne Nummer gingen nach draußen:** Die erste Antwort auf einen Anruf von draußen nannte dem Anbieter manchmal den Anschluss (`P-Asserted-Identity`), ein Wettlauf in Asterisk. Behoben mit der Option `I` beim Wählen, nachgestellt im Ablauf A14.

## Nur gegen das simulierte Amt geprüft
Diese Teile liefen nie gegen eine echte Gegenstelle:
- Leitungsart **Fritz!Box**
- Leitungsart **TK-Anlage** (ohne Anmeldung)
- andere Anbieter als Deutsche Giganetz, darunter sipgate. Offen ist dort, ob sipgate die eigene Nummer in der `P-Asserted-Identity` annimmt (die CME schickt `P-Preferred-Identity`).
- Nummern ohne + (`49…`), hinaus und herein
- **Notruf**, Reihenfolge der Leitungen und Ausweichen bei Ausfall
- Grenzen: Minuten pro Tag, gleichzeitige Gespräche, Sperre für Ausland
- mehrere Leitungen gleichzeitig

Über **TCP und TLS** hat sich noch keine Leitung angemeldet, auch nicht am simulierten Amt.

## Automatische Prüfung
- `tests/run.sh`: alle Python-Tests
- `tests/anlage/los.sh`: 41 Abläufe mit Test-Telefonen, S = intern, A = Leitungen

## Bekannte Grenzen
- Laufende Gespräche zählen erst am Ende zu den Minuten. Mehrere gleichzeitige können die Grenze überschreiten.
- Startet cme-web neu, während ein Gespräch gehalten wird, findet `*8` nichts. Startet Kamailio neu, wird das Übernehmen mit 403 abgelehnt.
- Alle Apps einer Anlage benutzen denselben Schlüssel und können damit Daten anderer Nummern abrufen. Das ist mit CME genauso.
- SIP-Adressen von außen (`name@domain`) gibt es ohne CME noch nicht.

## Noch nicht enthalten (Teilprojekt 3 und 4)
Voicemail, Ansagemenü, Konferenzen und Aufzeichnung ohne CME, Installationsskript, Assistent, Sicherung der Datenbank, Notruf bei Internetausfall.
