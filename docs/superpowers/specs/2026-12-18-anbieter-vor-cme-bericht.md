# Bericht: Anbieter enden in cme-web, Trunk zur CME (18.12.)

Branch `anbieter-vor-cme`. Entwurf `2026-12-18-anbieter-vor-cme-design.md`, Plan `docs/superpowers/plans/2026-12-18-anbieter-vor-cme.md`.

## Was gebaut ist

```
Anbieter  <-- UDP/TCP HOST_IP:5080 -->  Kamailio  <-- UDP HOST_IP:5065 -->  CME
              RTP rtpengine "ext"                   RTP rtpengine "int"
```

- **Tab „Leitungen“** (nur mit CME, `static/trunk.js`, API `/api/trunk…` in `trunk_web.py`, Kern `trunk.py`):
  - Leitungen mit Server, Port, UDP/TCP und Anmeldung (Kennwort verschlüsselt im DB-Dokument `trunk`).
  - Je Leitung: Ortsvorwahl, Rufnummern und Blöcke, Nummernformat (`+49…`, `49…`, `0049…`, national), Quelle der gerufenen Nummer (R-URI, To, „nur Kontoname“) und Absender-Kopfzeilen.
  - Global: Standardleitung und „Ohne passende Absendernummer ablehnen“ (gilt nie für 110/112).
  - Zustand je Leitung über `uac.reg_dump`.
  - Ohne öffentliche Adresse wird eine aktive Leitung abgelehnt: „Öffentliche IP fehlt“.
- **Dateien für Kamailio:**
  - `trunk` für die htable `tk`.
  - `trunk-uacreg` mit dem Klartext-Kennwort; Datei 0600, Ordner 0700, nie im Protokoll.
  - Beide entstehen über `passwd2htable.py --trunk/--uacreg` und werden alle 20 s neu geladen.
  - Die Anbieter-Hosts löst cme-web beim Speichern und alle 600 s auf.
- **Kamailio `WITH_TRUNK`:**
  - Wird nur gesetzt, wenn drei Dinge zutreffen: `ANLAGE=cme`, mindestens eine Leitung und eine öffentliche Adresse bekannt.
  - Ohne Leitung bleibt `kamailio.cfg` Zeichen für Zeichen gleich.
  - Routen:
    - `TRUNK_VON_ANBIETER`: unbekannter Anbieter → 403 und F2B.
    - `TRUNK_VON_CME`: nur von `CME_IP`, sonst stumm verworfen.
    - `TRUNK_AUTH`: `uac_auth` bei 401/407.
    - `TRUNK_SOCKET`: im Dialog.
  - Ändert sich ein/aus oder die öffentliche Adresse, startet Kamailio neu.
- **Tab Einrichtung**, Zeile „Trunk zu cme-web“: Vorschau der CME-Befehle mit URI-Klasse, eingehendem und abgehendem Dial-Peer (schlechtere preference). Sie laufen nur auf Knopfdruck.
- **README:** Abschnitt „Leitungen vor der CME“ mit Portweiterleitung und Einrichtung.

## Fehler, die die Abläufe fanden

1. **`uacreg` ließ sich nicht laden.**
   - Kamailio meldete „null value not allowed - field 6“, weil `realm`, `auth_ha1` und `auth_proxy` ohne `null` in der db_text-Kopfzeile standen.
   - Folge: Keine Leitung meldete sich an (TK1, TK3).
   - Behoben in `passwd2htable.py` (`string,null`), mit Unit-Test.
2. **rtpengine hielt `answer` für eine Wiederholung.**
   - Kamailio startet beim Einschalten der ersten Leitung von selbst neu. Danach wiederholten sich pid und Zähler im Cookie, rtpengine antwortete mit „duplicate“, und die Medien liefen an rtpengine vorbei (TK4).
   - Ohne CME war das seit T1 gelöst (`server_id` je Start zufällig).
   - Behoben: jetzt auch mit CME, sobald `WITH_TRUNK` gilt; ohne Leitung bleibt die Datei unverändert.
   - TK4 prüft jetzt, dass die Medienadresse Kamailios ist. `los.sh` scheitert an „didn't return ok“.

## Getestet

- `tests/trunk/los.sh` 8/8:
  - TK1 Anmeldung bei Giganetz.
  - TK2 eingehend G.722 Ende zu Ende, RTP beidseitig.
  - TK3 Giganetz „nur Kontoname“ mit Anrufer `0049…`.
  - TK4 Wahl nach Absender, Block, Standardleitung, Ablehnen, 110 trotz Ablehnen, Medien über rtpengine.
  - TK5 unbekannter Anbieter 403 mit F2B-Zeile.
  - TK6 Halten mit `m=video 0 … 255`.
  - TK7 :5065 von fremder Adresse verworfen.
  - TK8 Kennwort mit `:`, Leerzeichen und Sonderzeichen nicht im Protokoll.
- Ohne die Leitungen (`ROT=1`): 0/8.
- `tests/run.sh` 72/72.
- Testanlage ohne CME: S1, A1 und A19 grün (gemeinsame Teile von Kamailio und Entrypoint).

## Nicht geprüft

- Echte Leitungen von Deutsche Giganetz und easybell. Vorher prüfen, dass das Konto nirgends sonst angemeldet ist (CME, Anlage ohne CME).
- Echte CME:
  - welche Kopfzeilen sie heute an den Anbieter-Dial-Peer schickt (PPI, From-Format);
  - die erzeugten Dial-Peers;
  - Halten und Übernehmen am 8845;
  - Shared Line über den neuen Weg.
- Aufzeichnung über den neuen Dial-Peer (`media-class 8999`).
- T.38 und Fax.
- TCP zum Anbieter: Der Ersatz-Anbieter spricht nur UDP.
- Tab Leitungen im Browser mit echten Daten und Zuständen.
- sipgate: bleibt vorerst an der CME.

## Umstieg (Vorschlag, nur nach Freigabe)

1. `SIP_PUBLIC_IP` prüfen und am Router UDP/TCP 5080 auf docker01 weiterleiten.
2. Branch nach `main` übernehmen, aber nur in ruhiger Zeit: Portainer baut den Stack neu.
3. Tab Leitungen: easybell anlegen. Kamailio startet einmal neu. Das Konto vorher an der CME abmelden, falls es dort steht.
4. Tab Einrichtung: Trunk-Zeile ansehen und nach Freigabe ausführen. Der neue Dial-Peer kommt mit schlechterer preference dazu.
5. Testanrufe ein und aus, dann die preferences tauschen. Danach Giganetz ebenso.
