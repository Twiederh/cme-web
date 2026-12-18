# Task 4: Zentrale mit WITH_RAND (Kamailio) und Mehrfachanmeldung

## Umgesetzt
- `kamailio/passwd2htable.py --standorte`: Zeile `R <id>` → htable `standort` Schlüssel `rand` (Tunneladresse des Rands)
  und `rid` (Standort-ID); nur die erste gültige R-Zeile, nur wenn der Standort eine Adresse hat; `R x`, `R 2 3` ignoriert.
- `kamailio/entrypoint.sh`: `rand_da()`; `#!define WITH_RAND` nur mit `WITH_STANDORTE` und gültiger R-Zeile. Erscheint
  oder verschwindet die R-Zeile im Betrieb, startet Kamailio neu (wie bei WG_WARTET: db_dump, exit 1, Compose startet neu).
  Neu: `-M ${KAMAILIO_PKG_MB:-32}` (pkg-Speicher) nur mit `ANLAGE=asterisk` (siehe Abweichungen).
- `kamailio/kamailio.cfg.template`, alles in `#!ifdef WITH_RAND` (ohne Rand Ausgabe Zeichen für Zeichen gleich, auch CME):
  - htable `mehr` (32 s).
  - request_route: `X-CME-Amt-Leitung` vor dem Entfernen in `$var(amtln)` gemerkt.
  - GERAET_ADR: Hinweise des Rands nur, wenn `$var(tunnel) == 1`, `$si == $sht(standort=>rand)` und der Standort der
    Tunneladresse `rid` ist. Arten app|leitung|adresse (neu), ziel nur im Dialog; ohne Art nur ACK/CANCEL/OPTIONS ohne
    Benutzer; sonst `403 Art unbekannt` ohne F2B. app: `X-CME-Rand-Geraet` genau einmal, Regex, muss in `ha1` stehen →
    `randapp`. leitung: `ln=<id>` muss zum Rand gehören, sonst `403 Leitung gehört nicht zu diesem Standort` →
    `VON_RAND_LEITUNG`. adresse ohne WITH_EXT → 404. `X-CME-Rand`, `-Rand-Geraet`, `-Ziel-Uri` von jeder Quelle entfernt.
  - `route[VON_RAND_LEITUNG]`: REGISTER 403 „Anmeldung macht der Rand“, MEHRFACH, X-CME-Amt-Leitung neu gesetzt, RTP/AVP
    tunnel→int, an Asterisk `CME_IP:CME_PORT` über `udp:HOST_IP:CME_SIDE_PORT` (Asterisk erkennt per match_header).
  - `route[MEHRFACH]`: nur INVITE ohne To-Tag auf Leitungen des Rands; erster Weg (r/d) je Call-ID gewinnt, anderer Weg
    `482 Merged` ohne F2B; Wiederholungen auf demselben Weg gehen durch. Aufruf auch in VON_LEITUNG (direkter Weg).
  - `route[RAND_ROUTE]` (aus WITHINDLG): Folgeanfragen vom Rand: ≤ 4 Route-Einträge, erster = WG_IP, alle WG_IP/HOST_IP/
    Rand/EXT_NAME, sonst `403 Route nicht erlaubt`. In-Dialog-Anfragen werden nie über Kopfzeilen angemeldet.
  - REGISTER → `route[REGISTER_RAND]`: kein zweiter Digest; Nummer im To muss zum Gerät passen (403), genau ein Path auf
    die Tunneladresse des Rands (403 „Path nicht erlaubt“), received = X-CME-Quelle, geraet_st/adr, verspätete Abmeldung,
    alte Contacts gleicher Instanz entfernt, NOTIFY x-cme-app mit X-CME-Standort, ts_append.
  - FROM_APP: mit `randapp` kein Digest, Nummer im From geprüft (403), `$var(geraet)` = Gerät des Rands.
  - branch_route TO_APP: App hinter dem Rand (Ziel = Tunneladresse des Rands) bekommt RTP/AVP (SRTP macht der Rand).
  - EXT_CHECK: art adresse/ziel vom Rand → `extsock=1`, `pubsrc=0` (FROM_OUTSIDE: Domain-Regel, Alias, X-CME-Adresse;
    kein F2B an der Zentrale). FROM_EXT: rtpengine tunnel→int.
  - TO_EXT_OUT: mit gekoppeltem Rand nach allen Prüfungen (Domain-Regel usw.) an `sip:<rand>:5060;transport=tcp` über
    `tcp:WG_IP:5060` mit `X-CME-Ziel-Uri: sip:<user>@<domain>` (Regex wie im Vertrag, sonst 400), RTP/AVP zum Tunnel.
- `tests/anlage/los.sh` `kamailio_pruefen`: dritte Schleife WITH_RAND (Datei standorte mit `R 2`) mit Prüfung der Define.

## Tests
- `tests/run.sh test_kamailio_cfg` → `ok` (vorher rot an der WITH_RAND-Zusicherung). Neu: Fixture
  `tests/daten/kamailio-vor-rand.cfg` (Vorlage vor Task 4), gleiche Auswertung ohne WITH_RAND für 6 Kombinationen,
  entrypoint/passwd2htable, Strukturprüfungen der neuen Routen mit/ohne WITH_EXT.
- `kamailio -c` über die Funktion aus los.sh mit frisch gebautem Image (`rand4-kamailio`):
  WITH_EXT 0/1 × WITH_STANDORTE 0/1 × WITH_RAND 0/1 (6 Kombinationen) ok, Standort-Proxy ok, Rand-Proxy TLS=1/0 ok;
  ANLAGE=cme `check` ok.
- Live-Sonde (Kamailio der Zentrale allein im Container, Adressen an lo, gefälschter Rand 10.99.0.2, anderer Standort
  10.99.0.3; `scratchpad/probe/sonde.py`): Art unbekannt / ziel ohne Dialog / ohne Art → 403 Art unbekannt; fremde Leitung
  → 403 Leitung gehört nicht…; REGISTER Leitung → 403; Gerät unbekannt → 403; falsche Nummer → 403; REGISTER ohne/fremder
  Path → 403; REGISTER App → 200 (angemeldet über den Rand); anderer Standort mit Rand-Kopfzeilen → 407 (nicht vertraut);
  fremde Route / erste Route nicht Zentrale → 403; Mehrfach: direkt zuerst, dieselbe Call-ID über den Rand → 482 Merged.
- Voller `tests/run.sh`: 68 ok, kein FEHLER.

## Abweichungen vom Vertrag
1. Kamailio kennt „mehrfach“ je Leitung nicht (nicht in `standorte`): Entdoppelung gilt für alle Leitungen des Rands.
   Ohne Mehrfachanmeldung kommt ohnehin nur ein Weg vor, Wirkung gleich.
2. pkg-Speicher: Mit WITH_EXT+WITH_STANDORTE+WITH_RAND scheitert `kamailio -c` mit dem Standard 8 MB („could not allocate
   private memory from pkg pool“); ohne Rand lag die Grenze schon bei 7–8 MB. Daher `-M 32` (überschreibbar per
   `KAMAILIO_PKG_MB`) nur ohne CME; CME-Start unverändert. 32 MB je Prozess, ca. 30 Prozesse = mehr RAM (virtuell, pkg
   wird bei Bedarf belegt).
3. In-Dialog vom Rand: Prüfung der Route-Einträge statt „eigener zweiter Record-Route-Eintrag“ (der Rand setzt Route wie
   im Dialog; topos an der Zentrale). Ziel: kein Weiterleiten an Ziele, die die Zentrale nicht selbst eingetragen hat.

## Bedenken
- App über den Rand → Adresse: Der Anruf geht Rand → Zentrale → Rand mit derselben Call-ID. Am Rand überschreibt
  `art=>$ci` „app“ mit „ziel“, und rtpengine des Rands bekommt zweimal ein Angebot mit gleicher Call-ID/From-Tag. Das
  muss am Rand (Task 3) entschieden werden (z. B. art je Richtung/Via-Branch, rtpengine via-branch); E2E klärt es.
- `gerufen=exten` bei Rand-Leitungen: Asterisk sieht das Kürzel als Extension (R-URI `sip:<kürzel>@…`).
- WITH_RAND ohne WITH_EXT: Adressen über den Rand 404 (Adressen brauchen SIP_PUBLIC_DOMAIN an der Zentrale).
- Koppeln/Entkoppeln des Rands startet Kamailio der Zentrale neu (laufende Gespräche über Kamailio bleiben per topos-db,
  aber kurze Unterbrechung).
- X-CME-Device im NOTIFY x-cme-app ist bei Apps über den Rand klein geschrieben (kosmetisch).
- Kein Ende-zu-Ende-Test (Asterisk, rtpengine, echter Rand) in dieser Aufgabe.

## Dateien
kamailio/kamailio.cfg.template, kamailio/entrypoint.sh, kamailio/passwd2htable.py, tests/test_kamailio_cfg.py,
tests/daten/kamailio-vor-rand.cfg, tests/anlage/los.sh

## Nachbesserung nach Review von b46aa89

1. **MEDIA_OFFER (Zentrale, wichtig):** Im Zweig `ext == 3` „von draußen → zur App“ geht es, wenn der nächste Hop der
   Rand ist (`$nh(d) == $sht(standort=>rand)`), immer mit `RTP/AVP` in den Tunnel, nie `${APP_MEDIA}`/SRTP (auch
   re-INVITEs beim Halten). Nur in `#!ifdef WITH_RAND`, innerhalb `WITH_EXT`; ohne Rand Zeichen für Zeichen gleich
   (Fixture `kamailio-vor-rand.cfg`). Test: Struktur in `test_kamailio_cfg`, kein Ende-zu-Ende-Lauf an der Zentrale.
2. **Haarnadel (Rand):** App über den Rand → Zentrale → mit derselben Call-ID zurück an den Rand (`ZU_ADRESSE`). Der Teil
   nach draußen bekommt Flag 4 und eigene Schlüssel `z:<ci>` in `art`, `artq`, `srtp`, `ruf` (neue `route[BEIN]`:
   `$var(k)`, `$var(rz)`), bei rtpengine die Call-ID `z-<ci>` (`call-id=`-Flag des Moduls, alle offer/answer/manage/
   delete). Erkannt an `;cme-z=1` in der eigenen Record-Route (von draußen: erste Route vor der Prüfung; aus dem
   Tunnel: `check_route_param` nach `loose_route`). `VON_APP` merkt die Adresse der App (`artq=>a:<ci>`, 180 s);
   `ZU_ADRESSE` bindet damit den Teil der App an ihre Adresse (sonst gäbe sich die Gegenstelle ohne `cme-z` als App
   aus). `ANTWORT`, `RUF_OFFEN`, `RUF_WEG`, `FEHLER`, `ZWEIG_ENDE`, `MEDIEN`, `WITHINDLG` laufen über `BEIN`.
   Sonde `tests/rand/haarnadel.sh` (Rand-Image ohne Netz; App über TLS mit Digest, Zentrale als topos-Attrappe,
   Gegenstelle über TLS mit eigener CA, rtpengine-Attrappe NG/bencode): 4 Läufe „ALLE OK“ – re-INVITE und BYE von
   App und Gegenstelle gehen durch, Dritter mit Route eines der beiden Teile 404, Gegenstelle mit Route der App 404,
   App mit Route der Gegenstelle 404; rtpengine sieht `<ci>` und `z-<ci>` getrennt (offer/answer/delete je Teil).
   Die Route-Prüfung der Zentrale (`RAND_ROUTE`) braucht nichts Neues: Mit topos sieht der Rand nur seine eigenen
   Record-Routes.
3. **gerufen=ruri (EXTEN) bei Rand-Leitungen:** `VON_LEITUNG` des Rands schreibt in die R-URI zur Zentrale den
   Kontonamen (`lauth u:<id>`), wenn der Anbieter das Kürzel des Rands ruft – wie auf dem direkten Weg
   (`contact_user`=Konto, der Anbieter ruft `sip:<Konto>@…`). Hat der Anbieter einen eigenen Benutzer in der R-URI
   (Kürzel nur als `line` im To), bleibt dieser (wie am Standort-Proxy, der `$rU` behält). Test in `test_kamailio_rand`.
4. **MEHRFACH atomar:** Prüfen und Setzen von `mehr=>$ci` unter `sht_lock`/`sht_unlock`, Vergleich danach mit der
   gelesenen Kopie (kein return/exit in der Sperre; Test).
5. **rand_da:** Adresse mit Oktetten 0–255 wie `passwd2htable.py` (`2 10.99.0.300` → kein `WITH_RAND`; Test).

Tests: `test_kamailio_cfg`, `test_kamailio_rand` ok; `kamailio -c` Zentrale (st/ext/rand, alle 6 Kombinationen) und
Rand (TLS an/aus) ok; `tests/run.sh` voll 69/69 ok, rc 0.

Grenzen (für den Bericht):
- Mehrfachanmeldung: Ruft der Anbieter seriell (zweiter Versuch derselben Call-ID über den anderen Weg innerhalb von
  32 s, z. B. nach Zeitüberschreitung des ersten), bekommt der zweite 482. Anbieter mit eigener Call-ID je
  Registrierung werden nicht erkannt (zwei Anrufe, beide klingeln).
- Haarnadel: Der Teil der App ist an die Adresse der App beim ersten INVITE gebunden; wechselt sie im Gespräch
  (Mobilnetz ↔ WLAN), lehnt der Rand ihre Folgeanfragen mit 404 ab (ohne Haarnadel unverändert ungebunden).
- rtpengine nur als Attrappe in der Sonde (geprüft: Kamailio schickt `call-id=z-<ci>` wirklich als Call-ID), kein Ton;
  MEDIA_OFFER der Zentrale nur strukturell geprüft.

## Nachbesserung nach Review von 30f4562

1. **Teil der App bei einer Haarnadel ohne IP-Bindung:**
   - `artq=>a:<ci>` ist ganz weg (VON_APP und ZU_ADRESSE).
   - VON_APP setzt bei INVITE, SUBSCRIBE und REFER in der Record-Route `;cme-a=<Prüfwert>`, berechnet in `route[A_PRUEFWERT]`: md5(Geheimnis ":" Call-ID), erste 16 Zeichen, wie `cme-nb` am Standort-Proxy.
   - Das Geheimnis erzeugt entrypoint.sh (Rolle rand) einmal als `db/ra_geheim` (0600, bleibt über Neustarts). Kamailio liest es aus der htable `geheim`; die Tabelle `geheim_r` liegt nur unter `/run/kamailio` (0600), im Datenordner nur der Verweis. Es steht nie in einer Befehlszeile und nie in der Konfiguration.
   - WITHINDLG von draußen: Gibt es `art=>z:<ci>` (Haarnadel) und fehlt `cme-z`, muss `cme-a` der Route passen, sonst DIALOG_FREMD (404).
   - Ohne Haarnadel ändert sich nichts: Apps sind weiter an keine Adresse gebunden, die Prüfung greift nur bei `z:<ci>`.
2. **Kontoname in der R-URI escaped:**
   - `rand_tabellen.ruri_benutzer()` = `quote(benutzer, safe="")` wie `contact_user` in waehlplan.py, abgelegt als lauth `r:<id>`.
   - Ist der Name nicht darstellbar (kein Text, leer, mehr als 128 Zeichen nach dem Escapen), gibt es keinen Eintrag, und der Rand nimmt das Kürzel. Kamailio prüft den Wert zusätzlich gegen `^[A-Za-z0-9._~%-]{1,128}$`.
3. Der Kommentar zu VON_RAND_LEITUNG in kamailio.cfg.template (innerhalb `WITH_RAND`) und der Vertrag in task-3-report.md nennen jetzt: R-URI-Benutzer = escapter Kontoname oder Kürzel.
4. Sonde `tests/rand/haarnadel.py`:
   - Neu: Die App wechselt mitten im Gespräch die Adresse (198.51.100.50 → .52); re-INVITE und BYE von dort gehen durch.
   - Neu: Die Gegenstelle nimmt die Route der App ohne `cme-z` bzw. mit erfundenem `cme-a` → 404. Ein Dritter mit der Route der App ohne `cme-a` → 404. Keine der abgelehnten Anfragen erreicht den Tunnel.
   - Die Sonde war schon vor dieser Änderung sporadisch rot: 1 von 4 Läufen auf 30f4562, ohne 407 auf das erste INVITE. Ursache war, dass der Lese-Faden der App vor dem ersten Senden auf dem SSL-Socket startete. Er startet jetzt erst danach.

Prüfungen:
- `test_kamailio_rand`: ok, mit neuen Prüfungen für cme-a, Geheimnis, `kunde@anbieter.de` → `kunde%40anbieter.de`, `+49…` → `%2B49…` und den Rückfall auf das Kürzel.
- `test_kamailio_cfg`: ok.
- `kamailio -c`: ok für alle 6 Kombinationen der Zentrale und für den Rand mit und ohne TLS.
- haarnadel.sh: „ALLE OK“ in 7 von 7 Läufen nach dem Fix.
- Ende zu Ende (Sonde im Scratchpad): Anbieter → Rand → Attrappe der Zentrale bekam `INVITE sip:kunde%40anbieter.de@10.99.0.1` bzw. `sip:%2B4961871234@10.99.0.1`.
- `tests/run.sh`: 69/69 ok, rc 0.

Grenzen:
- Nach einem Neustart des Rands mit neuem Datenordner (Geheimnis neu erzeugt) bekommt der Teil der App in einer laufenden Haarnadel 404. Neustarts mit demselben Volume behalten das Geheimnis.
- Wer die Route der App mitliest, also ein Mitleser auf dem Weg der App, kennt `cme-a`. TLS schützt das wie bei `cme-nb`.

## Nachbesserung nach Review von 48f6375

1. **Fail-closed beim Geheimnis für cme-a:**
   - `route[A_PRUEFWERT]` setzt `$var(aw) = ""`, wenn `$sht(geheim=>ra)` fehlt oder nicht `^[0-9a-f]{32}$` ist.
   - VON_APP schreibt dann kein cme-a in die Record-Route und protokolliert einen Fehler.
   - WITHINDLG lehnt den Teil der App bei einer Haarnadel mit leerem Prüfwert ab: 404 über DIALOG_FREMD, Protokoll „Geheimnis für cme-a fehlt“.
   - entrypoint.sh startet nicht (Exit 1), wenn `db/ra_geheim` nach dem Erzeugen nicht aus genau einer Zeile mit 32 Hexziffern besteht (`grep -c ''` = 1 und `grep -qxE`). Das Geheimnis steht weiter in keiner Befehlszeile.
2. **Keine Record-Route in der Haarnadel:**
   - Bringt das INVITE aus dem Tunnel bei einer Haarnadel (`art=app`, Flag 4) eine Record-Route mit, lehnt ZU_ADRESSE es mit 400 „Record-Route nicht erlaubt“ ab und protokolliert das, bevor BEIN und die eigene Record-Route laufen. So kann cme-a nie über den Teil nach draußen gehen.
   - Abgleich mit der Zentrale (Konfiguration gelesen): `topos` ist ohne `event_route[topos:…]` und ohne Ausnahme-Flags geladen und gilt für jede weitergeleitete Anfrage. Es ersetzt Via, Record-Route und Contact, auch beim INVITE über TO_EXT_OUT an den Rand (`force_send_socket(tcp:WG_IP:5060)`, `route(RELAY)`). Die Zentrale schickt also keine Record-Route mit; die Sonde hatte das schon früher gezeigt (der Rand sah nur seine eigenen Einträge). Die neue Prüfung greift nur, wenn sich das ändert.

Prüfungen:
- `test_kamailio_rand`: ok, mit neuen Prüfungen für A_PRUEFWERT leer, kein leeres cme-a, DIALOG_FREMD bei leerem Prüfwert, Abbruch des Entrypoints, 400 bei Record-Route. `test_kamailio_cfg`: ok.
- `kamailio -c`: ok für alle 6 Kombinationen der Zentrale und für den Rand mit und ohne TLS.
- Abfrage der Datei mit dem Geheimnis per Shell: eine Zeile → gültig; zwei Zeilen, leer, kein Hex oder fehlend → ungültig.
- haarnadel.sh:
  - normal: „ALLE OK“ (2 von 2).
  - `HN_MODUS=leer` (Geheimnis per `htable.delete` entfernt): Die Route der App hat kein cme-a; re-INVITE ohne bzw. mit leerem cme-a → 404, nichts erreicht den Tunnel; im Protokoll steht die Fehlerzeile.
  - `HN_MODUS=rr` (die Attrappe der Zentrale schickt eine Record-Route mit): 400 an die Zentrale, die Gegenstelle bekommt kein INVITE.
- `tests/run.sh`: 69/69 ok, rc 0.

Grenze: Fehlt das Geheimnis zur Laufzeit, scheitert der Teil der App bei einer Haarnadel ganz (auch das ACK auf die 200). Das ist so gewollt: fail-closed.
