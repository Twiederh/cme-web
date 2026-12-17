# CME Phone für Windows

Win32-App (C++20, MSVC) auf derselben SIP-Schicht wie iPhone und Mac: baresip/libre mit der C-Schicht
`../third_party/cmesip`. Sie verhält sich wie die Mac-App über Kamailio: Symbol im Infobereich und Anruf-Fenster unten rechts.

| | |
|---|---|
| Anmeldung | über das Gateway (Kamailio), Pool `MOB<Nummer>`, eigener Gerätename aus cme-web, TLS wenn cme-web es anbietet, sonst TCP; RFC 5626 (`sipnat=outbound`) und feste `+sip.instance` |
| Audio | WASAPI (baresip-Modul `wasapi`), G.722, G.711 A/µ, Opus; SRTP (SDES) zum Gateway |
| Eingehend | Anruf-Fenster mit **Voicemail** (302 an die Voicemail-Nummer), **Ablehnen** (603), **Annehmen**, Klingelton `Ring01.wav` |
| Im Gespräch | **Stumm**, **Halten** (re-INVITE mit `Call-Info: <urn:x-cisco-remotecc:hold>`, meldet `/client/v1/held`), **Tasten** (DTMF), **Auflegen** |
| Übernehmen | Hält ein anderes Gerät derselben Nummer, kommt die Meldung über den Long-Poll `/client/v1/events` (`type: held`), Knopf **Übernehmen** (INVITE mit Replaces) |
| Kollegen | Fenster „Kollegen“ (Infobereich-Menü): Besetztanzeige der internen Anschlüsse (Punkt in Zustandsfarbe, Name, Nummer, Zustand), Doppelklick wählt, Kontextmenü **Heranholen** (nur bei „klingelt“, nur ohne CME), **Ausblenden**/**Einblenden**, Häkchen **Unsichtbar**. Die Liste kommt von `/client/v1/praesenz`, Änderungen über den Long-Poll (`praesenz`), nur bei sichtbarem Fenster |
| Nachrichten | Fenster „Nachrichten“ (Infobereich-Menü, nur wenn cme-web den Chat meldet: `info.chat`; Zahl ungelesener in Klammern): Chat mit internen Anschlüssen, die eine App haben (Liste links, Verlauf rechts, Eingabe unten, **Neue Nachricht** aus `/client/v1/chat/ziele`). Enter sendet, Strg+Enter neue Zeile, höchstens 2000 Zeichen (Unicode-Scalars wie der Server). Status ✓ gesendet, ✓✓ zugestellt, ✓✓ gelesen. Änderungen kommen über den Long-Poll (`type: chat`, ohne Text), die App holt dann `seit=<stand>` seitenweise. Neue Nachricht: Infobereich-Meldung, im Gespräch mit `NIIF_NOSOUND`. Logik in `src/chat_logik.h`, Test ohne Windows: `sh tests/run_chat_logik_test.sh` |
| Wählen | Wähltastatur (Strg+D oder Klick aufs Symbol), Anrufliste, `tel:`/`sip:`/`callto:`-Links |
| Sonstiges | Autostart, Neuanmeldung nach Netzwechsel und Ruhezustand, Protokoll (inkl. SIP) in `%APPDATA%\CME Phone\cmephone.log` |

Noch nicht: Video, Bildschirmfreigabe, Tischtelefon-Steuerung, lokale Aufnahme, Voicemail abhören.

## Bauen

Voraussetzungen (einmalig):

```powershell
winget install --source winget Git.Git
winget install --source winget Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

Dann im Repo:

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\build.ps1
```

* Beim ersten Mal holt das Skript die Quellen (feste Versionen aus `third_party/fetch.sh`, mit `patches/`) nach
  `third_party/src/`, baut OpenSSL über vcpkg (`third_party/src/vcpkg`, dauert einige Minuten) und danach
  libg722, Opus, libre und baresip (statisch, `/MT`) nach `softphone/windows/build/deps`.
* `-Deps` baut die Abhängigkeiten neu (z. B. nach Änderungen an `patches/`; das passiert auch automatisch, wenn
  `patches/` oder `fetch.sh` neuer sind), `-Debug` die App als Debug-Build.
* Ergebnis: `softphone\windows\build\app\CMEPhone.exe` plus `cacert.pem` (Wurzelzertifikate für TLS). Beide
  Dateien zusammen weitergeben bzw. in einen Ordner kopieren. Weitere DLLs braucht die App nicht.
* Build-Nummer = Anzahl der Commits (wie bei iOS/Mac), `+` am Hash bei uncommitteten Änderungen.

## Einrichten

1. **cme-web → Tab Softphone → Mobilgeräte**: ein Gerät für den PC anlegen (z. B. `MOBpc` mit der Nummer).
2. CME Phone starten → **Einstellungen**: cme-web-Adresse, App-Schlüssel, Nebenstelle, Gerätename.
   **Speichern** holt alles Weitere von cme-web und meldet an. Der Status steht unten im Fenster und im
   Tooltip des Symbols.
3. Optional **Standard-App für Anrufe …**: unter Windows → Standard-Apps CME Phone für `TEL` wählen.

Die Einstellungen liegen in der Registry unter `HKCU\Software\CME Phone`. App-Schlüssel und SIP-Passwort sind
dort mit DPAPI verschlüsselt, also nur für diesen Windows-Benutzer lesbar.

## Firewall

Windows fragt beim ersten Start, ob CME Phone im Netzwerk kommunizieren darf. Für **private Netzwerke** zulassen.
RTP läuft über UDP 30000–30999, die Anmeldung als ausgehende TCP/TLS-Verbindung zum Gateway.

## Aufbau

```
build.ps1            Quellen holen, Abhängigkeiten + App bauen (MSVC, CMake, Ninja aus den Build Tools)
CMakeLists.txt       App; cmesip.c mit den Definitionen von libre (re-config.cmake)
src/main.cpp         Start, eine Instanz, tel:-Links an die laufende Instanz
src/app.cpp          Hauptfenster (unsichtbar), Infobereich, Protokoll, Netz-/Ruhezustands-Ereignisse
src/sip.cpp          Konto, Anrufe, Halten/Übernehmen, Long-Poll /client/v1/events (wie SIPManager.swift)
src/http.cpp         /client/v1/... über WinHTTP, Ausweichen auf den Gateway-Namen (wie ClientAPI.swift)
src/settings.cpp     Registry, DPAPI, Autostart, URL-Handler
src/ui_*.cpp         Anruf-Fenster, Wähltastatur, Anrufliste, Einstellungen, Protokoll
../third_party/cmesip/cmevideo_stub.c   Video-Funktionen ohne Video (Windows)
```
