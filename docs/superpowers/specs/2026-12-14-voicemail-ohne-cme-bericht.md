# Bericht: Voicemail ohne CME

Stand 14.12.2026. Zum Plan `docs/superpowers/plans/2026-12-14-voicemail-ohne-cme.md`, Teilprojekt 3, erster Teil.

## Ergebnis
Anschlüsse und Gruppen haben im Betrieb ohne CME ein Postfach. Nachrichten gibt es in der App, auf der Benutzerseite, am Telefon mit `*98` und per E-Mail, Tischtelefone zeigen neue Nachrichten an. Mit `ANLAGE=cme` (Standard) bleibt alles wie bisher.

Abgenommen am 15.12. auf der Testanlage mit Mac, iPhone und Gigaset N610. Offen ist nur der Versand über einen echten Mailserver.

## Echte Geräte
| Ablauf | Ergebnis |
|---|---|
| Nachrichtenanzeige am Gigaset N610 | ok (15.12.) |
| Nachricht über die Deutsche Giganetz, App, `*98`, Löschen, Anzeige aus | ok (15.12.) |
| Knopf „Voicemail“ an Mac und iPhone, das andere Gerät verstummt | ok nach Korrektur (15.12.) |
| „Nicht stören“ auf allen Geräten | ok (15.12.) |
| E-Mail über einen echten Mailserver, mit und ohne Abschrift | offen |

Alles andere ist nur mit Test-Telefonen geprüft (Abläufe V1 bis V15 in `tests/anlage/los.sh`).

## Was dabei auffiel
- **Anrufer landete nach dem Gespräch im Postfach**, wenn das Gespräch vorher übernommen worden war. Behoben, Ablauf V14.
- **Knopf „Voicemail“ ging nicht** (Abnahme 15.12.): Die Apps holen ihre Einstellungen nur beim Start. War da noch kein Postfach angelegt, kannten sie keine Nummer für den Knopf und schickten „besetzt“, die übrigen Geräte klingelten weiter. Ohne CME bekommen die Apps die Nummer jetzt immer. Wer schon vorher eingerichtet war, muss die App einmal neu starten.
- **Falsche Nachricht gelöscht:** Asterisk merkt sich beim Abhören am Telefon Plätze, nicht Nachrichten, und löscht erst beim Auflegen. Löschte währenddessen jemand in der App, verschwand eine Nachricht, die niemand gelöscht hatte. Jetzt hört immer nur einer ein Postfach am Telefon ab, und die App lehnt Löschen und Verschieben solange ab. Ablauf V15. **Mit der CME besteht der Fehler vermutlich weiter**, die Voicemail dort arbeitet genauso und wurde nicht geändert.

## Bekannte Grenzen
- **PIN:** `*98<Nummer>` erlaubt drei Versuche je Anruf, aber beliebig viele Anrufe. Das geht nur von angemeldeten Geräten aus, nicht von draußen.
- **Ordner am Telefon:** Wer eine Nachricht im Telefonmenü nach „Arbeit“, „Familie“ oder „Freunde“ verschiebt, sieht sie nicht mehr in App und Oberfläche. Beim Löschen des Anschlusses zählt die Rückfrage sie nicht mit.
- **Löschen eines Anschlusses, während jemand aufspricht:** Die Nachricht kann übrig bleiben, der nächste Anschluss mit dieser Nummer bekäme sie. Sehr selten.
- **Antwortet Asterisk zäh,** kann die Nachrichtenanzeige die Meldung „Übernehmen“ um einige Sekunden verzögern.
- **Zurück auf eine ältere Fassung** geht bei einer Anlage ohne CME nur mit der Sicherung der Datenbank. Ältere Images lehnen die neue ab. Anlagen mit CME sind nicht betroffen.
