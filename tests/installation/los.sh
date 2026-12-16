#!/bin/sh
# Ende-zu-Ende-Test der Installation (installation/install.sh, Dienste-Agent): Images aus dem Repo bauen, in eine
# eigene Registry schieben, install.sh in einem leeren Debian-12-„Server“ mit eigenem dockerd (privilegiert) laufen
# lassen und die Abläufe I1–I12 fahren (tests/installation/ablaeufe.py, von außen tests/installation/pruefer.py).
# Braucht Docker, kein GitHub; aus dem Internet nur die festen Images von Traefik und Pebble (Docker Hub, ghcr.io).
#   tests/installation/los.sh            alles, danach wegräumen
#   BLEIBT=1 tests/installation/los.sh   danach stehen lassen (wegräumen: tests/installation/los.sh --weg)
# Alles heißt cmeinst-*: Container cmeinst-registry, cmeinst-server, Netz cmeinst-netz, Volumes cmeinst-*.
# Versionen: „alt“, „neu“ (cme-web mit Label cmeinst.version=neu) und „kaputt“ (cme-web ändert Daten, endet mit
# Exit 1 und hat kein tar, tests/installation/kaputt/), als
# Image-Tags je ein fester 40-stelliger SHA. Protokolle: $LOGS (Standard /tmp/cmeinst).
# Festes Netz 172.28.250.0/24 (Registry .2, Server .3, Pebble .4, pebble-challtestsrv .5, Prüfer .9): Gibt es auf dem
# Rechner schon ein Docker-Netz oder eine Route in diesem Bereich, scheitert `docker network create` – dann NETZ unten
# ändern. Zertifikate (I10) stellt Pebble aus (Test-CA, tests/installation/pebble/); challtestsrv löst jeden Namen,
# also auch $NAME, auf den Server auf. Der Prüfer liegt im äußeren Netz und gilt für die Anlage als öffentlich.
cd "$(dirname "$0")/../.." || exit 1
LOGS=${LOGS:-/tmp/cmeinst}
NETZ=172.28.250
REGISTRY=$NETZ.2:5000          # so sehen Server und Anlage die Registry
SERVER=$NETZ.3
PEBBLE_IP=$NETZ.4
DNS_IP=$NETZ.5
PRUEFER_IP=$NETZ.9
NAME=anlage.test
TRAEFIK=traefik:v3.3.5                      # wie in installation/docker-compose.yml
PEBBLE_BILD=ghcr.io/letsencrypt/pebble:2.7.0
DNS_BILD=ghcr.io/letsencrypt/pebble-challtestsrv:2.7.0
sha() { printf 'cmeinst-%s' "$1" | git hash-object --stdin; }
ALT=$(sha alt); NEU=$(sha neu); KAPUTT=$(sha kaputt)
# Bild im Repo : Name in der Registry
BILDER="web:cme-web voicemail:cme-voicemail kamailio:cme-kamailio rtpengine:cme-rtpengine relay:cme-push-relay recorder:cme-recorder"

# Standard-Aufräumen behält die gebauten cmeinst-*-Images als Cache für den nächsten Lauf, --weg entfernt auch sie.
weg() {
    docker rm -f cmeinst-server cmeinst-registry cmeinst-pruefer cmeinst-pebble cmeinst-challtestsrv >/dev/null 2>&1
    docker network rm cmeinst-netz >/dev/null 2>&1
    docker volume rm cmeinst-server-docker cmeinst-registry-daten cmeinst-pebble >/dev/null 2>&1
    docker rmi cmeinst-neu:web cmeinst-kaputt:web >/dev/null 2>&1
    return 0
}
if [ "${1:-}" = --weg ]; then
    weg
    docker rmi cmeinst-web cmeinst-voicemail cmeinst-kamailio cmeinst-rtpengine cmeinst-relay cmeinst-recorder \
        cmeinst-server >/dev/null 2>&1
    exit 0
fi
weg
[ "${BLEIBT:-}" ] || trap weg EXIT
trap 'exit 130' INT TERM
mkdir -p "$LOGS"
beginn=$(date +%s)

echo "Images bauen …"
bauen() {   # bauen <name> <ordner>
    docker build -t "cmeinst-$1" "$2" >"$LOGS/bauen-$1.log" 2>&1 || { tail -30 "$LOGS/bauen-$1.log"; exit 1; }
}
bauen web . ; bauen voicemail ./asterisk ; bauen kamailio ./kamailio ; bauen rtpengine ./rtpengine
bauen relay ./push-relay ; bauen recorder ./recorder ; bauen server tests/installation
printf 'FROM cmeinst-web\nLABEL cmeinst.version=neu\n' | docker build -q -t cmeinst-neu:web - >/dev/null || exit 1
docker build -q -t cmeinst-kaputt:web tests/installation/kaputt >/dev/null || exit 1
for b in "$TRAEFIK" "$PEBBLE_BILD" "$DNS_BILD"; do
    docker image inspect "$b" >/dev/null 2>&1 || docker pull -q "$b" >/dev/null || { echo "$b lässt sich nicht laden"; exit 1; }
done

echo "Registry und Server …"
docker network create --subnet "$NETZ.0/24" cmeinst-netz >/dev/null || exit 1
docker run -d --name cmeinst-registry --network cmeinst-netz --ip "$NETZ.2" \
    -v cmeinst-registry-daten:/var/lib/registry registry:2.8.3 >/dev/null || exit 1
# Pebble: eigene Test-CA für die ACME-Schnittstelle (lego prüft sie), DNS über challtestsrv, HTTP-01 an Port 80
docker run --rm -v cmeinst-pebble:/zert -v "$PWD/tests/installation/pebble:/q:ro" --entrypoint sh cmeinst-server \
    /q/zertifikat.sh /zert "$PEBBLE_IP" || { echo "Test-CA für Pebble gescheitert"; exit 1; }
docker run -d --name cmeinst-challtestsrv --network cmeinst-netz --ip "$DNS_IP" "$DNS_BILD" \
    -defaultIPv4 "$SERVER" -defaultIPv6 "" -http01 "" -https01 "" -tlsalpn01 "" -doh "" >/dev/null || exit 1
docker run -d --name cmeinst-pebble --network cmeinst-netz --ip "$PEBBLE_IP" \
    -e PEBBLE_VA_NOSLEEP=1 -e PEBBLE_VA_ALWAYS_VALID=0 -e PEBBLE_WFE_NONCEREJECT=0 \
    -v cmeinst-pebble:/zert:ro -v "$PWD/tests/installation/pebble/pebble.json:/pebble.json:ro" \
    "$PEBBLE_BILD" -config /pebble.json -dnsserver "$DNS_IP:8053" >/dev/null || exit 1
docker run -d --privileged --init --name cmeinst-server --hostname cmeinst-server --network cmeinst-netz --ip "$SERVER" \
    -e DOCKER_REGISTRY="$REGISTRY" -v cmeinst-server-docker:/var/lib/docker -v cmeinst-pebble:/pebble:ro \
    -v "$PWD/installation:/installation:ro" -v "$PWD/tests/installation:/test:ro" -v "$PWD/tests/anlage:/anlage:ro" \
    cmeinst-server >/dev/null || exit 1
i=0
until docker exec cmeinst-server docker info >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || { echo "dockerd im Server startet nicht"; docker exec cmeinst-server tail -20 /var/log/dockerd.log; exit 1; }
    sleep 1
done

# Docker Desktop erreicht einen veröffentlichten Port der Registry nicht (Daemon in der VM, 127.0.0.1 ist dort
# nicht der Mac). Deshalb: Images in den Server laden, dort mit den Tags der Versionen in die Registry schieben
# und wieder löschen, damit install.sh und der Agent wirklich aus der Registry laden.
echo "Images in die Registry …"
docker save cmeinst-web cmeinst-voicemail cmeinst-kamailio cmeinst-rtpengine cmeinst-relay cmeinst-recorder \
    cmeinst-neu:web cmeinst-kaputt:web "$TRAEFIK" | docker exec -i cmeinst-server docker load >"$LOGS/push.log" 2>&1 \
    || { echo "Images lassen sich nicht in den Server laden"; tail -5 "$LOGS/push.log"; exit 1; }
docker exec -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e ZIEL="$REGISTRY/twiederh" -e BILDER="$BILDER" \
    -e TRAEFIK="$TRAEFIK" -e REGISTRY="$REGISTRY" cmeinst-server sh -c '
    set -e
    # Traefik aus der Registry (Server ohne Docker Hub): install.sh bekommt TRAEFIK_IMAGE
    docker tag "$TRAEFIK" "$REGISTRY/$TRAEFIK"
    docker push -q "$REGISTRY/$TRAEFIK"
    docker rmi -f "$REGISTRY/$TRAEFIK" "$TRAEFIK" >/dev/null
    for b in $BILDER; do
        quelle=cmeinst-${b%%:*} name=${b#*:}
        for v in alt neu kaputt; do
            bild=$quelle
            [ "$name" = cme-web ] && [ "$v" != alt ] && bild=cmeinst-$v:web
            case $v in alt) tag=$ALT ;; neu) tag=$NEU ;; kaputt) tag=$KAPUTT ;; esac
            docker tag "$bild" "$ZIEL/$name:$tag"
            docker push -q "$ZIEL/$name:$tag"
            docker rmi -f "$ZIEL/$name:$tag" >/dev/null
        done
    done
    docker image prune -af >/dev/null
    [ -z "$(docker images -q)" ]' >>"$LOGS/push.log" 2>&1 \
    || { echo "Push in die Registry gescheitert"; tail -5 "$LOGS/push.log"; exit 1; }
echo "vorbereitet nach $(($(date +%s) - beginn)) s"

ablaeufe() {
    docker exec -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e REGISTRY="$REGISTRY" -e NAME="$NAME" \
        -e TRAEFIK_BILD="$REGISTRY/$TRAEFIK" -e PEBBLE="https://$PEBBLE_IP:14000/dir" cmeinst-server \
        python3 -u /test/ablaeufe.py "$@"
}
# Prüfer: anderer Rechner im äußeren Netz (öffentliche Adresse für die Anlage)
pruefer() {     # pruefer <entrypoint> <argumente …>
    e=$1; shift
    docker run --rm -i --name cmeinst-pruefer --network cmeinst-netz --ip "$PRUEFER_IP" -e SERVER="$SERVER" \
        -v "$PWD/tests/installation:/test:ro" --entrypoint "$e" cmeinst-server "$@"
}
ablaeufe
rc=$?

if [ "$rc" = 0 ]; then
    # I8 von außen: ein anderer Rechner im selben Netz erreicht cme-web, aber nicht den Agent
    if ! pruefer curl -fsS -o /dev/null --max-time 5 "http://$SERVER:8080/healthz"; then
        echo "✗ I8: cme-web von außen nicht erreichbar (Gegenprobe)"; rc=1
    elif pruefer curl -sS -o /dev/null --max-time 5 "http://$SERVER:9095/status" 2>/dev/null; then
        echo "✗ I8: Agent von außen unter $SERVER:9095 erreichbar"; rc=1
    else
        echo "✓ I8 Agent von außen ($SERVER:9095) nicht erreichbar, cme-web (:8080) schon"
    fi
fi
[ "$rc" = 0 ] && { pruefer python3 -u /test/pruefer.py i9 || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i10 || rc=1; }
if [ "$rc" = 0 ]; then
    # Zustand (Passwort, TOTP-Geheimnis) per stdin, nicht auf der Kommandozeile
    docker exec cmeinst-server cat /tmp/cmeinst-zustand.json | pruefer python3 -u /test/pruefer.py i11 || rc=1
    [ "$rc" = 0 ] && { ablaeufe i11_nach || rc=1; }
fi
[ "$rc" = 0 ] && { ablaeufe i12 || rc=1; }

if [ "$rc" != 0 ]; then
    docker exec cmeinst-server sh -c 'docker compose -p cme --project-directory /opt/cme-anlage logs --no-color --timestamps; cat /tmp/install-*.log' \
        >"$LOGS/dienste.log" 2>&1
    docker logs cmeinst-pebble >"$LOGS/pebble.log" 2>&1
    echo "Protokoll der Dienste und von install.sh: $LOGS/dienste.log"
    echo "FEHLER nach $(($(date +%s) - beginn)) s"
else
    echo "Alle Abläufe grün nach $(($(date +%s) - beginn)) s"
fi
exit "$rc"
