# Umzug von der CME auf die Anlage ohne CME – Entwurf

Stand 18.12.2026. Entscheidungen Thomas: Gigaset und Softphones sind kritisch, Cisco-Telefone nicht; eine Leitung
je Cisco-Telefon, weitere über BLF-Tasten (`2026-12-18-blf-tasten-design.md`); Anlage auf **„telefon“
(192.168.11.111)**; **alle internen Nummern dreistellig**.

## Zweck

Die CME (vcube 192.168.11.4) und der Stack `cmeconfig` auf docker01 werden durch die Anlage ohne CME
(`ANLAGE=asterisk`) ersetzt. Die Telefone ziehen nacheinander um, die CME läuft bis zum Schluss parallel weiter.

## Bestand auf der CME (gelesen 18.12. per `show`)

| DN | Rufnummer | Name | neue interne Nummer |
|---|---|---|---|
| 1 | +4961874191279 | Keller | 279 |
| 2 | +4961874191286 | Thomas Wiederhold | 286 |
| 4 | +4961872024990 | Thomas | 990 |
| 5 | +4961874170058 | Petra | **offen** (058 hat 0 vorn) |
| 8 | +4961874192090 | – | **offen** (090) |
| 9 | +4961874192092 | Windows | **offen** (092) |
| 11 | +4961874191282 | Petra Wiederhold | 282 |
| 16 | +4961874191278 | Haustür (GDS3727) | 278 |
| 17 | +4961874191283 | test | 283 |
| 6, 7, 10, 12–15 | 300–306 | – | 300–306 |

Geräte: Gigaset N610 (Pool 1: 286 und 282), 8845 (Pool 4: 286, 990, 058, 090 → künftig 286 plus BLF), ATA192
(300/301), Pool 6/11/12/13 (weitere Geräte mit 286/282 bzw. 306), Haustür (Pool 14), Apps (MOB-Pools 282, 286,
092). Voicemail auf 8000 (Weiterleitung bei besetzt und nach 20 s für 279, 286, 282). Leitungen: sipgate
(Anmeldung `sipconnect.sipgate.de`), Webex Calling (Local Gateway, Anmeldung bei `…bcld.webex.com`), Dial-Peer zu
192.168.11.112:5080. 90 Dateien per `tftp-server` (Klingeltöne, Hintergründe 800x480x24, Firmware 8845/6901/ATA190/
8851).

## Ziele

1. Anlage auf „telefon“ als dauerhafte Anlage (heute Testanlage mit einer echten Leitung bei 185.39.86.104).
2. Anschlüsse mit dreistelligen Nummern, je Rufnummer der CME eine Rufnummer in der Anlage, Ziel der Anschluss;
   Voicemail je Anschluss wie heute (besetzt und nach 20 s).
3. **Gigaset (kritisch):** zwei SIP-Konten am N610 (286 und 282), je ein Gerät in der Anlage; prüfen: ein- und
   ausgehend, Halten, Übernehmen, Hinweis-Anruf, Nachrichtenanzeige, beide Konten gleichzeitig.
4. **Softphones (kritisch):** iPhone, iPad, Mac, Windows über `sip-gw.wiederhol.de` (TLS 5061, Push). Umzug per
   **neuer Einrichtung mit QR-Code** je Gerät (Vorgabe, da die Apps auf die volle Rufnummer eingerichtet sind und
   den Nummernwechsel nicht selbst übernehmen). Zuerst ein Testgerät auf 283, dann die übrigen.
5. Cisco-Dateien: alle 90 per TFTP von der CME holen (ändert nichts an der CME), als ZIP im Tab „Cisco-Telefone“
   hochladen; nicht ins Repo.
6. Cisco-Telefone (unkritisch): 8845/8851 mit einer Leitung, ATA, 6901; DHCP-Option 150 erst nach Freigabe.
7. Leitungen zuletzt; ein Konto beim Anbieter darf nur an einer Stelle angemeldet sein.

## Nicht-Ziele

- Keine automatische Übernahme der CME-Konfiguration als Werkzeug; der Bestand ist klein (16 DNs), die Anlage
  wird einmalig über die Oberfläche bzw. die API angelegt (Skript im Scratch, nicht im Repo).
- Keine zweite Leitung je Cisco-Telefon.

## Anti-Ziele

- Kein Ausfall von Gigaset und Apps: Jeder Schritt bleibt umkehrbar, bis die Leitungen umgeschaltet sind.
- Keine Änderung an der CME, an Router/DHCP/DNS oder an Anbieterkonten ohne Freigabe im Chat.
- Keine Pushes auf `main` während laufender Gespräche (Portainer deployt neu).

## Reihenfolge

1. Anlage auf „telefon“ prüfen (Version, Module, Sicherung), Testanschluss 283.
2. Anschlüsse, Rufnummern, Postfächer anlegen (ohne Leitungen nach draußen nur intern prüfbar).
3. Ein Testgerät (App) auf 283 über die Anlage; dann Gigaset-Konto 2 testweise auf 283.
4. Dateien von der CME holen und hochladen; altes 8845 am Prüfstand auf die neue Datei.
5. Leitungen: Reihenfolge und Zeitpunkt mit Thomas; sipgate in der Anlage ungeprüft (CME schickt PPI, Anlage PAI).
6. Gigaset und Apps umstellen, `sip-gw.wiederhol.de` (Portweiterleitung/DNS) auf „telefon“ – an einem Termin.
7. CME und Stack `cmeconfig` abschalten erst nach einer Woche ohne Rückfall.

## Offen (Thomas)

- Dreistellige Nummern für …170058, …192090, …192092 (0 vorn ist ungültig).
- Webex Calling: Die CME ist Local Gateway; die Anlage kann das nicht. Wegfallen lassen oder ersetzen?
- Was hängt an 192.168.11.112:5080?
- Termin für Schritt 6 (Umschalten von `sip-gw.wiederhol.de`).
