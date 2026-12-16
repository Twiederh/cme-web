#!/bin/sh
# Ende-zu-Ende-Test der Installation (installation/install.sh, Dienste-Agent): Images aus dem Repo bauen, in eine
# eigene Registry schieben, install.sh in einem leeren Debian-12-„Server“ mit eigenem dockerd (privilegiert) laufen
# lassen und die Abläufe I1–I8 fahren (tests/installation/ablaeufe.py). Braucht Docker, kein ghcr.io, kein GitHub.
#   tests/installation/los.sh            alles, danach wegräumen
#   BLEIBT=1 tests/installation/los.sh   danach stehen lassen (wegräumen: tests/installation/los.sh --weg)
# Alles heißt cmeinst-*: Container cmeinst-registry, cmeinst-server, Netz cmeinst-netz, Volumes cmeinst-*.
# Versionen: „alt“, „neu“ (cme-web mit Label cmeinst.version=neu) und „kaputt“ (cme-web ändert Daten, endet mit
# Exit 1 und hat kein tar, tests/installation/kaputt/), als
# Image-Tags je ein fester 40-stelliger SHA. Protokolle: $LOGS (Standard /tmp/cmeinst).
# Festes Netz 172.28.250.0/24 (Registry .2, Server .3): Gibt es auf dem Rechner schon ein Docker-Netz oder eine Route
# in diesem Bereich, scheitert `docker network create` – dann NETZ unten ändern.
cd "$(dirname "$0")/../.." || exit 1
LOGS=${LOGS:-/tmp/cmeinst}
NETZ=172.28.250
REGISTRY=$NETZ.2:5000          # so sehen Server und Anlage die Registry
SERVER=$NETZ.3
sha() { printf 'cmeinst-%s' "$1" | git hash-object --stdin; }
ALT=$(sha alt); NEU=$(sha neu); KAPUTT=$(sha kaputt)
# Bild im Repo : Name in der Registry
BILDER="web:cme-web voicemail:cme-voicemail kamailio:cme-kamailio rtpengine:cme-rtpengine relay:cme-push-relay recorder:cme-recorder"

# Standard-Aufräumen behält die gebauten cmeinst-*-Images als Cache für den nächsten Lauf, --weg entfernt auch sie.
weg() {
    docker rm -f cmeinst-server cmeinst-registry cmeinst-pruefer >/dev/null 2>&1
    docker network rm cmeinst-netz >/dev/null 2>&1
    docker volume rm cmeinst-server-docker cmeinst-registry-daten >/dev/null 2>&1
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

echo "Registry und Server …"
docker network create --subnet "$NETZ.0/24" cmeinst-netz >/dev/null || exit 1
docker run -d --name cmeinst-registry --network cmeinst-netz --ip "$NETZ.2" \
    -v cmeinst-registry-daten:/var/lib/registry registry:2.8.3 >/dev/null || exit 1
docker run -d --privileged --init --name cmeinst-server --hostname cmeinst-server --network cmeinst-netz --ip "$SERVER" \
    -e DOCKER_REGISTRY="$REGISTRY" -v cmeinst-server-docker:/var/lib/docker \
    -v "$PWD/installation:/installation:ro" -v "$PWD/tests/installation:/test:ro" cmeinst-server >/dev/null || exit 1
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
    cmeinst-neu:web cmeinst-kaputt:web | docker exec -i cmeinst-server docker load >"$LOGS/push.log" 2>&1 \
    || { echo "Images lassen sich nicht in den Server laden"; tail -5 "$LOGS/push.log"; exit 1; }
docker exec -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e ZIEL="$REGISTRY/twiederh" -e BILDER="$BILDER" \
    cmeinst-server sh -c '
    set -e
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

docker exec -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e REGISTRY="$REGISTRY" cmeinst-server \
    python3 -u /test/ablaeufe.py
rc=$?

if [ "$rc" = 0 ]; then
    # I8 von außen: ein anderer Rechner im selben Netz erreicht cme-web, aber nicht den Agent
    pruefer() { docker run --rm --name cmeinst-pruefer --network cmeinst-netz --entrypoint curl cmeinst-server "$@"; }
    if ! pruefer -fsS -o /dev/null --max-time 5 "http://$SERVER:8080/healthz"; then
        echo "✗ I8: cme-web von außen nicht erreichbar (Gegenprobe)"; rc=1
    elif pruefer -sS -o /dev/null --max-time 5 "http://$SERVER:9095/status" 2>/dev/null; then
        echo "✗ I8: Agent von außen unter $SERVER:9095 erreichbar"; rc=1
    else
        echo "✓ I8 Agent von außen ($SERVER:9095) nicht erreichbar, cme-web (:8080) schon"
    fi
fi

if [ "$rc" != 0 ]; then
    docker exec cmeinst-server sh -c 'docker compose -p cme --project-directory /opt/cme-anlage logs --no-color --timestamps; cat /tmp/install-*.log' \
        >"$LOGS/dienste.log" 2>&1
    echo "Protokoll der Dienste und von install.sh: $LOGS/dienste.log"
    echo "FEHLER nach $(($(date +%s) - beginn)) s"
else
    echo "Alle Abläufe grün nach $(($(date +%s) - beginn)) s"
fi
exit "$rc"
