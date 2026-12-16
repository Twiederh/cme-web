# Cisco-Tischtelefone ohne CME – erste Prüfung (16.12.2026)

Frage: Was braucht ein Cisco 8845 mit Enterprise-Firmware, um ohne CME an Kamailio/Asterisk zu laufen?
Geprüft mit dem Prüfstand `tools/cisco_pruef.py` (HTTP 6970, SIP 5070, schreibt alles mit, baut keine Gespräche auf).
Das 8845 (Firmware `sip8845_65.14-4-1-0401-1`, CP-8845/14.4.1) wurde dafür per „Alternativer TFTP“ auf den Mac umgestellt.
Grundlage der Konfiguration: die Datei der CME (`more flash:/its/SEP5006AB818C20.cnf.xml`), geändert nur Server, Port, Transport TCP, zwei statt vier Leitungen, Testkennwort.

## Ergebnisse

**Bereitstellung**
- Das Telefon holt alles per **HTTP auf Port 6970**, TFTP nur als Rückfall. Reihenfolge beim Start:
  `CTLSEP<MAC>.tlv`, `ITLSEP<MAC>.tlv`, `ITLFile.tlv`, `CTU24.raw`, `SEP<MAC>.cnf.xml`, `<Netzwerk-Locale>/g3-tones.xml`,
  `AppDialRules.xml`, `<softKeyFile>`, `defaultheadsetconfig.json`. Fehlende Dateien außer `SEP<MAC>.cnf.xml` sind kein Hindernis.
- **Stolperstein:** Auf eine Antwort mit **HTTP/1.0** (Pythons `SimpleHTTPRequestHandler` als Standard) lädt das Telefon die Datei,
  verwirft sie aber, fragt `XMLDefault.cnf.xml` an, fällt auf TFTP zurück und meldet „Datei nicht gefunden“.
  Es behält dann die zwischengespeicherte Konfiguration (hier: die der CME, dort weiter angemeldet).
  Mit **HTTP/1.1** und `text/xml` nimmt es die Datei an. Das Telefon schickt nur `Host`, kein `User-Agent`.
- Ohne passende Datei fragt es `XMLDefault.cnf.xml` an. Ein neues Telefon erkennt man also an der Anfrage nach
  `SEP<MAC>.cnf.xml` (404) – bevor es sich irgendwo anmeldet.
- Ohne ITL/CTL (`Not Installed`) nimmt es unsignierte Dateien an. Die CME verteilt keine ITL.

**Anmeldung**
- TCP (`transportLayerProtocol` 1), Port aus `<sipPort>` in `callManagerGroup` (5070 wurde beachtet).
- Erstes REGISTER (Leitung 1) mit `multipart/mixed`: `bulkregisterreq` (alle Leitungen auf einmal) und `optionsind`
  (fragt, ob die Anlage für „hook status“, „shared line“ und „blf speed dial“ von sich aus NOTIFYs schickt).
  Der Prüfstand hat beides nicht bestätigt (einfaches 200 OK). Dann **meldet das Telefon jede weitere Leitung selbst an**
  (eigenes REGISTER, eigene Call-ID, Contact-Benutzer = `<contact>` der Leitung, z. B. `28228-218D`).
  Ein Nachbau der Sammelanmeldung ist also nicht nötig.
- Contact trägt `+sip.instance="<urn:uuid:00000000-0000-0000-0000-<mac>>"`, `+u.sip!devicename.ccm.cisco.com="SEP<MAC>"`,
  `+u.sip!model.ccm.cisco.com="36224"` (8845) und `video`. Die Instanz-UUID enthält die MAC → Kamailio kann Geräte eindeutig zuordnen.
- `Reason`-Kopf mit Firmware: `ActiveLoad=… InactiveLoad=…`.
- Ohne bestätigte „unot“ **abonniert das Telefon je Leitung `Event: dialog`** (`application/dialog-info+xml`, Expires 7200).
  Das ist das Standard-Paket; über dieses Abo müssten Belegt/Gehalten der Shared Line kommen (noch nicht geprüft).
- Zusätzlich je Start zwei REFER mit `application/x-cisco-alarm+xml` (`DeviceTLInfo`, `LastOutOfServiceInformation`) –
  nur Information, 202 genügt.
- Das Telefon hat `authName` aus der Datei, im Prüfstand ohne Digest. Für Kamailio muss Anmeldename je Leitung zur Nummer passen
  (CME schreibt überall `cisco`).

**Neustart aus der Ferne**
- `NOTIFY` an den Contact mit `Event: service-control`, `Content-Type: text/plain`, Inhalt `action=restart`,
  `RegisterCallId={<Call-ID eines REGISTER>}` und Versionsangaben (Nullen genügen; Format aus dem usecallmanager-Patch).
- Wirkt: 200 OK, Abmeldung beider Leitungen (Expires 0), neue Konfiguration geladen, nach 6 s wieder angemeldet.

## Quellen
- usecallmanager.nz (Gareth Palmer, Doku CC BY 4.0, Patch GPL-2.0): Asterisk-Patch für Cisco-Enterprise-Telefone,
  nur chan_sip (Asterisk 20; für 22 ein eigener überarbeiteter chan_sip), nicht pjsip.
  Konferenz, Parken, iDivert, Aufnahme, DND laufen über REFER mit `application/x-cisco-remotecc-request+xml`;
  unbehandelt antwortet Asterisk mit 503 (Forum: community.asterisk.org, Thema 107751).
- Sprachpakete und Firmware: `.cop.sgn` von Cisco, mit `stripsgn` entpacken; Sprachdatei 8845: `sl-bev-sip.jar`,
  Töne: `g3-tones.xml`.

## Offen
1. Gespräche gegen Asterisk (pjsip) über Kamailio: ein- und ausgehend, Codec G.722, Halten, Weiterleiten.
2. Shared Line: Was muss im dialog-NOTIFY stehen, damit das 8845 „belegt“/„gehalten“ der anderen Geräte zeigt und Übernehmen anbietet?
3. Softkeys mit remotecc (Konferenz, Parken): nachbauen, durch eigene Softkey-Datei ersetzen oder weglassen.
4. Sprache Deutsch ohne CME-Locale-Installer, Firmware-Ablage, HTTPS-Bereitstellung mit eigener ITL (Kennwort nicht im Klartext).
