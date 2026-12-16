#!/bin/sh
# Testanlage lokal starten, Abläufe mit Test-Telefonen fahren, wegräumen. Braucht Docker, keine echten Geräte.
#   tests/anlage/los.sh            alle Abläufe
#   tests/anlage/los.sh S1 S4      nur diese
#   BLEIBT=1 tests/anlage/los.sh   Anlage danach stehen lassen (wegräumen: tests/anlage/los.sh --weg)
#   OHNE_EXT=1 tests/anlage/los.sh S1 A1   Kamailio ohne Zugang von außen (kein WITH_EXT, wie eine Installation
#                                  ohne Zertifikat), Abläufe D fallen weg. Ein voller Lauf fährt danach von selbst
#                                  S1 S4 S12 A1 E1 in diesem Modus (OHNE_KURZ).
SKRIPT=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")   # absolut: der volle Lauf ruft sich nach dem cd selbst auf
cd "$(dirname "$0")/../.." || exit 1
# Protokolle je Modus: der angehängte Lauf ohne Zugang von außen überschreibt die des vollen Laufs nicht
LOGS=/tmp/anlagetest${OHNE_EXT:+-ohne-ext}
export NETZ=172.30.78 HOST_IP=172.30.78.20 SIP_DOMAIN=anlage.test
export CME_WEB_USER=- CME_WEB_PASS=-      # verlangt die Compose-Datei, im Test ohne Anmeldung
AMI_SECRET=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n'); export AMI_SECRET
OHNE_KURZ="S1 S4 S12 A1 E1"
dc() { docker compose --project-directory . -p anlagetest -f docker-compose.anlage.yml -f tests/anlage/docker-compose.test.yml \
  ${OHNE_EXT:+-f tests/anlage/docker-compose.ohne-ext.yml} "$@"; }
# Kamailio-Vorlage ohne CME mit und ohne WITH_EXT: kamailio -c (Syntax, Module, Routen). Nicht in tests/run.sh,
# dessen Image hat kein Kamailio; hier ist das Image der Testanlage schon gebaut.
kamailio_pruefen() {
  for ext in 0 1; do
    if aus=$(docker run --rm --network none --entrypoint sh -e ANLAGE=asterisk -e HOST_IP="$HOST_IP" -e CME_IP="$NETZ.10" \
        -e SIP_DOMAIN="$SIP_DOMAIN" -e EXT="$ext" anlagetest-kamailio -c '
        if [ "$EXT" = 1 ]; then
          mkdir -p /tls && openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=sip.anlage.test \
            -keyout /tls/key.pem -out /tls/cert.pem 2>/dev/null || exit 1
          export SIP_PUBLIC_DOMAIN=anlage.test SIP_GW_NAME=sip.anlage.test TLS_CERT_DIR=/tls
        fi
        /usr/local/bin/kamailio-entrypoint check >/tmp/k.log 2>&1 || { cat /tmp/k.log; exit 1; }
        if grep -q "kamailio: von außen" /tmp/k.log; then ist=1; else ist=0; fi
        [ "$ist" = "$EXT" ] || { echo "WITH_EXT ist $ist, erwartet $EXT"; exit 1; }' 2>&1); then
      echo "Kamailio-Vorlage WITH_ASTERISK, WITH_EXT=$ext: kamailio -c ok"
    else
      printf '%s\n' "$aus" | grep -E "ERROR|CRITICAL|WITH_EXT|error" | head -5
      echo "Kamailio-Vorlage WITH_ASTERISK, WITH_EXT=$ext: kamailio -c FEHLER"
      return 1
    fi
  done
}
weg() { dc --profile test down -v --remove-orphans >/dev/null 2>&1; }

if [ "${1:-}" = --weg ]; then weg; exit 0; fi
weg
[ "${BLEIBT:-}" ] || trap weg EXIT
trap 'exit 130' INT TERM
dc up -d --build --quiet-pull >"$LOGS-start.log" 2>&1 || { tail -30 "$LOGS-start.log"; exit 1; }
kamailio_pruefen || exit 1
rcdatei=$(mktemp)
{ dc run --rm -T ${OHNE_EXT:+-e OHNE_EXT=1} test python -u szenarien.py "$@"; echo $? >"$rcdatei"; } | while IFS= read -r zeile; do
  case "$zeile" in
    NEUSTART) dc kill anlage-asterisk; dc start anlage-asterisk ;;
    NEUANLEGEN) dc rm -sf anlage-asterisk; dc up -d --no-deps anlage-asterisk ;;   # wie bei einem Deployment
    SPOOLLEER) dc exec -T anlage-asterisk sh -c 'rm -rf /var/spool/asterisk/voicemail/default/*' ;;
    WEBAUS) dc kill anlage-web ;;
    WEBAN) dc start anlage-web ;;
    SPRACHEAUS) dc stop sprache ;;
    SPRACHEKILL) dc kill sprache ;;
    SPRACHEAN) dc start sprache ;;
    *) echo "$zeile" >&3 ;;
  esac >/dev/null 2>&1 </dev/null
done 3>&1
rc=$(cat "$rcdatei"); rm -f "$rcdatei"
# Fehler im Wählplan (fehlende Funktion, fehlendes Ziel) fallen in den Abläufen nicht immer auf.
# "Request to hangup": AmtSperre legt beide Leitungen auf, die zweite ist manchmal schon mit der ersten weg.
if dc logs --no-color --no-log-prefix anlage-asterisk 2>&1 | grep -v "Request to hangup non-existent" | grep -E "not registered|non-existent|No such function|No application|Unable to load module|Error loading module|could not be loaded|Unable to open|does not exist in any format|Unable to find"; then rc=1; fi
# Aufzeichnung: MixMonitor kann den Eingang nicht schreiben, der Recorder scheitert an einer Datei
if dc logs --no-color --no-log-prefix anlage-asterisk 2>&1 | grep -E "MixMonitor.*(Cannot|Unable|failed)"; then rc=1; fi
if dc logs --no-color --no-log-prefix anlage-recorder 2>&1 | grep -E "Auswertung fehlgeschlagen|keine Sprachdatei|Eingang: [A-Za-z]+Error|Traceback"; then rc=1; fi
# Antworten, die topos verstümmelt: Asterisk wiederholt seine Anfrage dann
if dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep "mandatory headers missing" | head -3 | grep .; then rc=1; fi
# Modus ohne Zugang von außen: Kamailio darf ihn wirklich nicht eingeschaltet haben
if [ "${OHNE_EXT:-}" ] && dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep "kamailio: von außen"; then
  echo "OHNE_EXT: Kamailio läuft trotzdem mit Zugang von außen"; rc=1
fi
if [ "$rc" -ne 0 ]; then
  dc logs --no-color --timestamps > "$LOGS.log" 2>&1
  echo "Protokoll der Dienste: $LOGS.log"
fi
# Voller Lauf: danach eine Auswahl ohne Zugang von außen (Standard einer Installation ohne Zertifikat)
if [ $# -eq 0 ] && [ -z "${OHNE_EXT:-}" ]; then
  echo "--- ohne Zugang von außen (OHNE_EXT=1): $OHNE_KURZ"
  weg
  # shellcheck disable=SC2086
  OHNE_EXT=1 sh "$SKRIPT" $OHNE_KURZ || rc=1
fi
exit "$rc"
