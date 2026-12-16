# Domain-Regeln und Adressen ohne CME – Bericht (16.12.)

Zweig `domain-regeln` (ab `main` 5c5a8a8). Entwurf: `2026-12-16-blf-chat-domains-design.md`, Schritt 1.

## Was gebaut ist

- **Regel** (`domains.py`): DB-Dokument `domains` = Modus `alle` (Standard), `nur`, `ausser` plus Liste. Einträge `example.com` oder `*.example.com` (nur Unterdomains), klein, Punycode, ohne Endpunkt; IPs, `*`, `*.com` abgelehnt, höchstens 200. Modus „nur“ mit leerer Liste sperrt alle fremden Domains.
- **API und Karte:** `GET/PUT /api/domains`, `POST /api/domains/pruefen`, `static/domains.js` (Karte „Adressen nach draußen“, Tab Anlage ohne CME, Tab Softphone mit CME, Warnung bei leerer „nur“-Liste).
- **Weg zu Kamailio:** `sip-aliases` bekommt `@m` und `@x`-Zeilen, `passwd2htable.py` legt sie in die htable `alias`.
- **Prüfung in Kamailio:** `route[DOMAIN_PRUEFEN]` an `FROM_OUTSIDE`, `TO_EXT_OUT` und `CME_TO_EXT` (nur mit CME). Ablehnung `403 Domain nicht erlaubt`, Protokoll nur mit Domain, kein F2B. Eigene Domains immer erlaubt: `SIP_PUBLIC_DOMAIN`, `SIP_GW_NAME`, weitere SIP-Domains und **`SIP_DOMAIN` (Realm)** (Zusatz gegenüber dem Plan, damit „nur“ die eigenen Apps über TLS nicht sperrt). Mit CME ändert sich `kamailio.cfg` nur um die Route und ihre Aufrufe (`tests/daten/kamailio-vorher.cfg`).
- **Ohne CME:** Adressen von draußen gehen an Asterisk auf die Extension `adresse` (`X-CME-Ziel` nur Ziffern, `X-CME-Adresse` = Absender); `[von-adresse]` (`waehlplan.py`) kennt nur Anschlüsse, Gruppen, Menüs und Räume. Ausgehend schickt Kamailio direkt nach draußen. Kein `*9`, `CME_TO_EXT` und `FROM_EXT_CONF` bleiben 403.

## Sicherheitsentscheidungen

- **Strenge Absenderprüfung:** `X-CME-Adresse` nur bei `^[a-z0-9+][a-z0-9._+-]*@[a-z0-9][a-z0-9.-]*$`. Exotische Benutzerteile (`%`, `!`, `~`) bekommen 403 „Absender nicht unterstuetzt“. Der Alias-Wert muss nur aus Ziffern bestehen (sonst 404 mit F2B).
- **FILTER-Zeichensatz `-a-z0-9._+@`:** Der Bindestrich muss vorn stehen. Am Ende gilt er in Asterisk als Bereich ab `@` und fällt weg (aus `my-firm.de` würde `myfirm.de`); in Asterisk geprüft.
- **Gefälschte Kopfzeilen:** `GERAET_HDR` entfernt `X-CME-Ziel` und `X-CME-Adresse` von Geräten und Anrufern draußen, `TO_EXT_OUT` vor dem Weg hinaus. `[anrufer]` überspringt bei gesetzter `ADRESSE` die Gerätezuordnung (keine Rechte für Adress-Anrufer, auch nicht per Menü-Taste oder REFER).
- **REFER von draußen** in einem Gespräch über eine Adresse: 403 „Verbinden nicht erlaubt“.
- Ohne `X-CME-Adresse` legt `[von-adresse]` auf; die Extension `adresse` selbst endet mit Hangup.

## Grenzen

- Der Absender (From) ist fälschbar: Die Regel ist Richtlinie, kein Schutz gegen vorgetäuschte erlaubte Domains.
- Ohne CME laufen ausgehende Adressanrufe an Asterisk vorbei: keine Aufzeichnung, keine Minutengrenzen, kein Halten über `halten.py`. Übernehmen per Replaces eines solchen Gesprächs geht nicht. Sie klingeln höchstens 30 s (`fr_inv_timer`), nicht 125 s. Rückruf vom Tischtelefon an Adressen ohne CME offen.
- **Offene Lücke:** Wählt eine App die eigene Domain mit Endpunkt (`anna@anlage.test.`), vergleicht `FROM_APP` ohne Punkt-Normalisierung und schickt den Anruf über `TO_EXT_OUT` hinaus. Nicht behoben, nicht getestet.
- D7 endet mit 404 von Asterisk statt 403 (verrät, dass die Adresse existiert und kein Ziel hat).
- `kamailio -c` findet Syntax- und Modulfehler, keine falschen Routennamen.

## Testanlage

- Gegenstelle `gegenstelle` (.32): Asterisk nur mit TLS 5061 (selbstsigniert), Endpunkte `anlage` und `gesperrt`, Anrufe per AMI-Originate mit gefälschten Kopfzeilen, eigener DNS `dns.py` (nur A-Einträge; `extra_hosts` genügt nicht, Kamailio und Asterisk lesen `/etc/hosts` nicht).
- Kamailio der Testanlage läuft jetzt immer `WITH_EXT` (`SIP_PUBLIC_DOMAIN=anlage.test`, `SIP_GW_NAME=sip.anlage.test`, Zertifikat per openssl im Container).
- Neuer Modus `OHNE_EXT=1` (`docker-compose.ohne-ext.yml`): D-Abläufe übersprungen, Lauf scheitert, wenn Kamailio „von außen“ meldet. Ein voller Lauf hängt `OHNE_EXT=1 los.sh S1 S4 S12 A1 E1` an. **Diese Verkettung lief nie in einem vollen Lauf**, nur der Modus einzeln.
- `los.sh` prüft vor den Abläufen `kamailio -c` mit und ohne `WITH_EXT`.
- Abläufe D1–D7: Ton und Kopfzeilen, Modi, Groß-/Kleinschreibung, `*.x` trifft nur Unterdomains, kein Leck von Name und Nummer an die Gegenstelle, 403 und gleicher Asterisk-Zähler, gefälschte Kopfzeilen wirkungslos, Alias auf 110 endet bei Asterisk.

## Geprüft

- Voller `tests/anlage/los.sh`: 103/103 ok (Task 7), danach D7 neu (ok, 404 von Asterisk), `OHNE_EXT=1 los.sh S1 S4 S12 A1 E1 D1` ok.
- `tests/run.sh`: siehe Schlusszeile im Task-Bericht.
- Karte im Tab Softphone mit CME (Demo) am 16.12. im Browser gesehen.

## Nicht geprüft

- Keine echte Gegenstelle, keine echten Geräte.
- Die Karte im Tab Anlage ohne CME wurde nicht im Browser angesehen.
- **CME-Betrieb mit Webex nicht getestet.** Nach Merge und Ausrollen: Webex-Anruf an die eigene Adresse mit Modus „alle“ und mit „ausser [webex.com]“. Das braucht die Freigabe des Nutzers und darf nicht während eines laufenden Tests geschehen. Ergebnis hier nachtragen.
- Kleinere Punkte in `los.sh` (Verkettung, siehe oben).
