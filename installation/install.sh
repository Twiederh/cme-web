#!/usr/bin/env bash
# Installation der Telefonanlage ohne CME (Asterisk hinter Kamailio, verwaltet in cme-web) auf Debian 12/13 oder
# Ubuntu 22.04/24.04:
#
#   curl -fsSL https://raw.githubusercontent.com/Twiederh/cme-web/main/installation/install.sh | sudo bash
#
# Ablauf (Entwurf docs/superpowers/specs/2026-12-16-installation-design.md, §4.1):
#   1. System und Ports prüfen   2. Docker aus dem offiziellen Repository   3. Version wählen (neuester Commit auf
#   main mit allen Images)   4. <CME_ZIEL>/docker-compose.yml, .env, version   5. Einmal-Passwort im Volume config
#   6. pull, up -d, warten auf /healthz, Adresse und Einmal-Passwort ausgeben.
# Ein zweiter Lauf repariert: vorhandene Werte in .env (Geheimnisse, IMAGE_TAG, NETZ …) bleiben, fehlende kommen
# dazu, die Compose-Datei wird nur geholt, wenn sie fehlt, ein vorhandenes Passwort bleibt. Updates macht der Agent.
#
# Umgebung (vor allem für Tests):
#   CME_ZIEL            Installationsordner (/opt/cme-anlage)
#   CME_QUELLE          Verzeichnis oder URL statt GitHub: <CME_QUELLE>/versionen.json (Antwort der GitHub-API
#                       /commits) und <CME_QUELLE>/<sha>/docker-compose.yml und traefik.yml – wie im Agent (agent.py)
#   IMAGE_PREFIX        Registry und Namensraum der Images (ghcr.io/twiederh). Ob ein Image existiert, fragt das
#                       Skript immer bei dieser Registry (HEAD auf das Manifest), auch mit CME_QUELLE; ghcr.io anonym
#                       mit Token, andere ohne Anmeldung. AGENT_REGISTRY_HTTP=1: http statt https (lokale Registry).
#   CME_PRUEFUNG_ARCH=0 Prüfung auf x86-64 abschalten (Test auf arm64)
#   TRAEFIK_IMAGE       anderes Traefik-Image (Test: Spiegel in der lokalen Registry); landet in .env
#   CME_OS_RELEASE      Pfad statt /etc/os-release;  CME_MEMINFO  Pfad statt /proc/meminfo
#   CME_LOG             Protokoll (/var/log/cme-anlage-install.log)
#   CME_GESUND_WARTEN   Sekunden bis cme-web /healthz beantworten muss (300)
#
# Einzelne Schritte für Tests: bash install.sh --nur <funktion> [argumente]
set -euo pipefail

CME_ZIEL=${CME_ZIEL:-/opt/cme-anlage}
CME_QUELLE=${CME_QUELLE:-}
CME_PRUEFUNG_ARCH=${CME_PRUEFUNG_ARCH:-1}
CME_OS_RELEASE=${CME_OS_RELEASE:-/etc/os-release}
CME_MEMINFO=${CME_MEMINFO:-/proc/meminfo}
CME_LOG=${CME_LOG:-/var/log/cme-anlage-install.log}

PROJEKT=cme
STANDARD_PREFIX=ghcr.io/twiederh
GITHUB_REPO=Twiederh/cme-web
BILDER=(cme-web cme-voicemail cme-kamailio cme-rtpengine cme-push-relay cme-recorder)   # wie BILDER in agent.py
HOECHSTENS_COMMITS=20
ALPHABET=ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789
RAM_MIN_KB=1800000            # „2 GB“: Server mit 2 GB melden etwas weniger als 2 GiB
PLATZ_MIN_KB=10000000         # 10 GB unter /opt
GESUND_WARTEN=${CME_GESUND_WARTEN:-300}   # s bis cme-web /healthz beantwortet
DOCKER_SCHLUESSEL=9DC858229FC7DD38854AE2D88D81803C0EBFCD88   # Fingerabdruck des Docker-Repository-Schlüssels
UA=cme-anlage-install
# Ports der Anlage (Entwurf §4.1 und installation/docker-compose.yml); dazu TCP WEB_PORT (8080)
PORTS_TCP=(80 443 5060 5061 5062 5080 8092)   # 5080: Leitungen nach draußen (Kamailio)
WEB_PORT_PRUEFEN=8080
PORTS_UDP=(5060 5062 5064 5066 5067 5068 5074 5080)   # 5067: SIP über UDP von außen (Kamailio mit Zertifikat)
PORTS_UDP_BEREICH=(40000 40399)
# Prozesse der Anlage, die beim zweiten Lauf schon auf ihren Ports sitzen dürfen
EIGENE_PROZESSE=(docker-proxy kamailio rtpengine python3 python)

meldung() { printf '%s\n' "$*" >&2; }
fehler() { printf 'FEHLER: %s\n' "$*" >&2; exit 1; }
warnung() { printf 'WARNUNG: %s\n' "$*" >&2; }

# ---------------------------------------------------------------------------------------------------------------
# 1. Prüfen

pruefe_system() {
    [ "$(id -u)" = 0 ] || fehler "Bitte als root starten (… | sudo bash)."
    [ -r "$CME_OS_RELEASE" ] || fehler "$CME_OS_RELEASE fehlt: unbekanntes System. Unterstützt: Debian 12/13, Ubuntu 22.04/24.04."
    local id ver name
    id=$(os_wert ID)
    ver=$(os_wert VERSION_ID)
    name=$(os_wert PRETTY_NAME)
    case "$id:$ver" in
        debian:12 | debian:13 | ubuntu:22.04 | ubuntu:24.04) ;;
        *) fehler "${name:-$id $ver} wird nicht unterstützt. Unterstützt: Debian 12/13, Ubuntu 22.04/24.04." ;;
    esac
    if [ "$CME_PRUEFUNG_ARCH" != 0 ]; then
        local arch
        arch=$(uname -m)
        [ "$arch" = x86_64 ] || fehler "Prozessor $arch wird nicht unterstützt, die Images gibt es nur für x86-64."
    fi
    meldung "System: ${name:-$id $ver}"
}

os_wert() {
    local z
    z=$(grep -E "^$1=" "$CME_OS_RELEASE" | tail -n 1) || true
    z=${z#*=}
    z=${z#\"}; z=${z%\"}; z=${z#\'}; z=${z%\'}
    printf '%s' "$z"
}

# pruefe_ressourcen [warnen]: mit „warnen“ (zweiter Lauf, die Anlage gibt es schon) nur Warnungen statt Abbruch
pruefe_ressourcen() {
    local ram platz ort mangel=fehler
    [ "${1:-}" = warnen ] && mangel=warnung
    ram=$(awk '/^MemTotal:/ {print $2}' "$CME_MEMINFO")
    [ "${ram:-0}" -ge "$RAM_MIN_KB" ] || $mangel "Zu wenig Arbeitsspeicher: $((${ram:-0} / 1024)) MB, nötig sind mindestens 2 GB."
    ort=$CME_ZIEL
    while [ ! -d "$ort" ]; do ort=$(dirname "$ort"); done
    platz=$(df -Pk "$ort" | awk 'NR == 2 {print $4}')
    [ "${platz:-0}" -ge "$PLATZ_MIN_KB" ] || $mangel "Zu wenig Platz unter $ort: $((${platz:-0} / 1024 / 1024)) GB frei, nötig sind mindestens 10 GB."
}

# ss und ip (Paket iproute2) braucht die Prüfung der Ports und Netze: iproute_noetig ss|ip
iproute_noetig() {
    command -v "$1" >/dev/null 2>&1 \
        || fehler "$1 fehlt. Bitte das Paket iproute2 installieren (apt-get install iproute2) und erneut starten."
}

# Läuft die Anlage schon (zweiter Lauf)? Dann dürfen ihre eigenen Prozesse auf den Ports sitzen.
anlage_laeuft() {
    command -v docker >/dev/null 2>&1 || return 1
    [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJEKT" 2>/dev/null)" ]
}

pruefe_ports() {
    local eigene=0 belegt=() proto zeile port prozess p liste
    WEB_PORT_PRUEFEN=$(env_wert WEB_PORT)          # .env gilt (zweiter Lauf), sonst Umgebung wie in schreibe_env
    WEB_PORT_PRUEFEN=${WEB_PORT_PRUEFEN:-${WEB_PORT:-8080}}
    [[ $WEB_PORT_PRUEFEN =~ ^[0-9]{1,5}$ ]] || fehler "Ungültiger WEB_PORT: $WEB_PORT_PRUEFEN"
    iproute_noetig ss
    anlage_laeuft && eigene=1
    for proto in tcp udp; do
        # -l zeigt bei UDP die gebundenen (UNCONN) Sockets. Scheitert ss (zu alt für -H), nicht „Ports frei“ melden.
        liste=$(ss -Hln"${proto:0:1}"p 2>&1) || fehler "Portprüfung (${proto^^}) gescheitert: ss -Hln${proto:0:1}p meldet: ${liste:0:200}"
        while IFS= read -r zeile; do
            [ -n "$zeile" ] || continue
            port=$(awk '{print $4}' <<<"$zeile")
            port=${port##*:}
            [[ $port =~ ^[0-9]+$ ]] || continue
            port_noetig "$proto" "$port" || continue
            prozess=$(sed -n 's/.*users:(("\([^"]*\)".*/\1/p' <<<"$zeile")
            if [ "$eigene" = 1 ]; then
                for p in "${EIGENE_PROZESSE[@]}"; do
                    [ "$prozess" = "$p" ] && continue 2
                done
            fi
            belegt+=("${proto^^} $port (${prozess:-unbekannter Prozess})")
        done <<<"$liste"
    done
    if [ "${#belegt[@]}" -gt 0 ]; then
        meldung "Diese Ports braucht die Anlage, sie sind belegt:"
        for p in "${belegt[@]}"; do meldung "  $p"; done
        fehler "Ports belegt. Bitte die genannten Programme beenden oder umziehen und die Installation erneut starten."
    fi
    meldung "Ports frei."
}

port_noetig() {
    local proto=$1 port=$2 p
    if [ "$proto" = tcp ]; then
        [ "$port" = "$WEB_PORT_PRUEFEN" ] && return 0
        for p in "${PORTS_TCP[@]}"; do [ "$port" = "$p" ] && return 0; done
    else
        for p in "${PORTS_UDP[@]}"; do [ "$port" = "$p" ] && return 0; done
        [ "$port" -ge "${PORTS_UDP_BEREICH[0]}" ] && [ "$port" -le "${PORTS_UDP_BEREICH[1]}" ] && return 0
    fi
    return 1
}

# ---------------------------------------------------------------------------------------------------------------
# 2. Docker

docker_bereit() {
    command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1
}

docker_installieren() {
    fremdes_docker
    if docker_bereit; then
        meldung "Docker mit Compose ist vorhanden."
        return 0
    fi
    meldung "Docker wird aus dem offiziellen Repository installiert …"
    local id codename arch fpr gpgdir
    id=$(os_wert ID)
    codename=$(os_wert VERSION_CODENAME)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q </dev/null || fehler "apt-get update ist gescheitert."
    apt-get install -y -q ca-certificates curl gnupg </dev/null || fehler "Hilfsprogramme lassen sich nicht installieren."
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/$id/gpg" -o /etc/apt/keyrings/docker.asc.neu \
        || fehler "Der Schlüssel des Docker-Repositorys lässt sich nicht laden."
    gpgdir=$(mktemp -d)        # eigener Schlüsselbund, nichts im Schlüsselbund von root
    fpr=$(GNUPGHOME=$gpgdir gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc.neu 2>/dev/null \
        | awk -F: '/^fpr:/ {print $10; exit}') || true
    rm -rf "$gpgdir"
    if [ "$fpr" != "$DOCKER_SCHLUESSEL" ]; then
        rm -f /etc/apt/keyrings/docker.asc.neu
        fehler "Der Schlüssel des Docker-Repositorys hat einen unerwarteten Fingerabdruck (${fpr:-keiner})."
    fi
    mv /etc/apt/keyrings/docker.asc.neu /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    arch=$(dpkg --print-architecture)
    printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/%s %s stable\n' \
        "$arch" "$id" "$codename" >/etc/apt/sources.list.d/docker.list
    apt-get update -q </dev/null || fehler "apt-get update (Docker-Repository) ist gescheitert."
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin </dev/null \
        || fehler "Docker lässt sich nicht installieren."
    systemctl enable --now docker >/dev/null 2>&1 || true
    docker_bereit || fehler "Docker ist installiert, aber 'docker compose' funktioniert nicht."
}

# Docker aus anderer Quelle: Snap und podman-docker nie (auch mit funktionierendem 'docker compose'),
# docker.io aus der Distribution nur, wenn Compose v2 fehlt. Nie darüber installieren.
fremdes_docker() {
    local gefunden=""
    if command -v snap >/dev/null 2>&1 && snap list docker >/dev/null 2>&1; then
        gefunden="Docker aus Snap (snap list docker)"
    fi
    if paket_installiert podman-docker; then
        gefunden="${gefunden:+$gefunden, }Paket podman-docker"
    fi
    if [ -n "$gefunden" ]; then
        meldung "Gefunden: $gefunden. Damit läuft die Anlage nicht zuverlässig (Pfade, Rechte, Compose)."
        meldung "Bitte entfernen (snap remove docker bzw. apt-get remove podman-docker) und install.sh erneut"
        meldung "starten; es installiert Docker dann aus download.docker.com."
        fehler "Fremde Docker-Installation: $gefunden. Bitte entfernen."
    fi
    if paket_installiert docker.io && ! docker_bereit; then
        meldung "Gefunden: Paket docker.io ohne Compose v2 ('docker compose' fehlt). Bitte entweder"
        meldung "  - docker.io entfernen (apt-get remove docker.io) und install.sh erneut starten (es installiert"
        meldung "    Docker dann aus download.docker.com), oder"
        meldung "  - docker-compose-plugin aus dem offiziellen Docker-Repository einrichten, so dass 'docker compose' geht."
        fehler "Fremde Docker-Installation: Paket docker.io ohne Compose v2. Bitte entfernen oder docker-compose-plugin einrichten."
    fi
    return 0
}

paket_installiert() {
    dpkg -s "$1" 2>/dev/null | grep -q '^Status: install ok installed'
}

hilfsprogramme() {
    local fehlt=()
    { command -v ss >/dev/null 2>&1 && command -v ip >/dev/null 2>&1; } || fehlt+=(iproute2)
    command -v curl >/dev/null 2>&1 || fehlt+=(curl ca-certificates)
    command -v python3 >/dev/null 2>&1 || fehlt+=(python3)
    [ "${#fehlt[@]}" -eq 0 ] && return 0
    meldung "Installiere ${fehlt[*]} …"
    DEBIAN_FRONTEND=noninteractive apt-get update -q </dev/null || fehler "apt-get update ist gescheitert."
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${fehlt[@]}" </dev/null \
        || fehler "${fehlt[*]} lässt sich nicht installieren."
}

# ---------------------------------------------------------------------------------------------------------------
# 3. Version

# Inhalt von <CME_QUELLE>/<pfad> (Verzeichnis oder URL) bzw. einer https-Adresse
quelle_holen() {
    case "$1" in
        http://* | https://*) curl -fsSL -A "$UA" --max-time 60 "$1" ;;
        *) cat "$1" ;;
    esac
}

versionen_adresse() {
    if [ -n "$CME_QUELLE" ]; then
        printf '%s/versionen.json' "${CME_QUELLE%/}"
    else
        printf 'https://api.github.com/repos/%s/commits?sha=main&per_page=30' "$GITHUB_REPO"
    fi
}

compose_adresse() {
    if [ -n "$CME_QUELLE" ]; then
        printf '%s/%s/docker-compose.yml' "${CME_QUELLE%/}" "$1"
    else
        printf 'https://raw.githubusercontent.com/%s/%s/installation/docker-compose.yml' "$GITHUB_REPO" "$1"
    fi
}

traefik_adresse() {
    if [ -n "$CME_QUELLE" ]; then
        printf '%s/%s/traefik.yml' "${CME_QUELLE%/}" "$1"
    else
        printf 'https://raw.githubusercontent.com/%s/%s/installation/traefik/traefik.yml' "$GITHUB_REPO" "$1"
    fi
}

declare -A REGISTRY_TOKEN=()
REGISTRY_FEHLER=""

# Gibt es <IMAGE_PREFIX>/<name>:<tag>? 0 ja, 1 nein (nur 404), 2 Registry nicht erreichbar oder verweigert
# (Grund in REGISTRY_FEHLER: HTTP-Code bzw. Netzfehler). Nur 404 heißt „fehlt“, sonst würde z. B. eine
# Ratenbegrenzung (429) still zu einer älteren Version führen.
bild_da() {
    local name=$1 tag=$2 prefix host pfad repo schema=https code antwort
    prefix=${IMAGE_PREFIX:-$STANDARD_PREFIX}
    host=${prefix%%/*}
    pfad=""
    [ "$host" != "$prefix" ] && pfad=${prefix#*/}
    repo=${pfad:+$pfad/}$name
    [ "${AGENT_REGISTRY_HTTP:-}" = 1 ] && schema=http
    local kopf=(-H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json")
    if [ "$host" = ghcr.io ]; then
        if [ -z "${REGISTRY_TOKEN[$repo]:-}" ]; then
            antwort=$(curl -fsS -A "$UA" --max-time 20 "https://ghcr.io/token?scope=repository:$repo:pull") \
                || { REGISTRY_FEHLER="kein Token von ghcr.io"; return 2; }
            REGISTRY_TOKEN[$repo]=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])' <<<"$antwort") \
                || { REGISTRY_FEHLER="unerwartete Token-Antwort von ghcr.io"; return 2; }
        fi
        kopf+=(-H "Authorization: Bearer ${REGISTRY_TOKEN[$repo]}")
    fi
    code=$(curl -sS -I -o /dev/null -w '%{http_code}' -A "$UA" --max-time 20 "${kopf[@]}" \
        "$schema://$host/v2/$repo/manifests/$tag") || true
    case "$code" in
        2??) return 0 ;;
        404) return 1 ;;
        000 | "") REGISTRY_FEHLER="keine Verbindung" ;;
        *) REGISTRY_FEHLER="HTTP $code" ;;
    esac
    return 2
}

# Neuester Commit auf main (höchstens 20 zurück), für den alle Images existieren; gibt den SHA aus.
waehle_version() {
    local adresse liste sha name rc
    adresse=$(versionen_adresse)
    meldung "Suche die neueste Version mit allen Images …"
    liste=$(quelle_holen "$adresse") || fehler "Liste der Versionen nicht erreichbar ($adresse)."
    liste=$(python3 -c '
import json, re, sys
daten = json.load(sys.stdin)
if not isinstance(daten, list):
    sys.exit(1)
shas = [c.get("sha", "") for c in daten if isinstance(c, dict)]
print("\n".join([s for s in shas if re.fullmatch(r"[0-9a-f]{40}", s)][:int(sys.argv[1])]))
' "$HOECHSTENS_COMMITS" <<<"$liste") || fehler "Unerwartete Antwort statt der Liste der Versionen ($adresse)."
    for sha in $liste; do
        for name in "${BILDER[@]}"; do
            rc=0
            bild_da "$name" "$sha" || rc=$?
            [ "$rc" = 2 ] && fehler "Registry ${IMAGE_PREFIX:-$STANDARD_PREFIX} nicht erreichbar ($REGISTRY_FEHLER bei $name:${sha:0:7}). Später erneut versuchen."
            if [ "$rc" = 1 ]; then
                meldung "  ${sha:0:7}: $name fehlt noch"
                continue 2
            fi
        done
        printf '%s\n' "$sha"
        return 0
    done
    fehler "Keine der letzten $HOECHSTENS_COMMITS Versionen hat alle Images unter ${IMAGE_PREFIX:-$STANDARD_PREFIX}. Später erneut versuchen."
}

compose_holen() {
    local sha=$1 ziel="$CME_ZIEL/docker-compose.yml" adresse
    adresse=$(compose_adresse "$sha")
    quelle_holen "$adresse" >"$ziel.neu" || { rm -f "$ziel.neu"; fehler "Compose-Datei der Version ${sha:0:7} nicht erreichbar ($adresse)."; }
    grep -q '^services:' "$ziel.neu" || { rm -f "$ziel.neu"; fehler "Unerwarteter Inhalt statt der Compose-Datei ($adresse)."; }
    chmod 0644 "$ziel.neu"
    mv "$ziel.neu" "$ziel"
}

# Statische Konfiguration von Traefik nach <CME_ZIEL>/traefik/traefik.yml (der Stack bindet sie ein)
traefik_holen() {
    local sha=$1 ziel="$CME_ZIEL/traefik/traefik.yml" adresse
    adresse=$(traefik_adresse "$sha")
    mkdir -p "$CME_ZIEL/traefik"
    quelle_holen "$adresse" >"$ziel.neu" || { rm -f "$ziel.neu"; fehler "Traefik-Konfiguration der Version ${sha:0:7} nicht erreichbar ($adresse)."; }
    grep -q '^entryPoints:' "$ziel.neu" || { rm -f "$ziel.neu"; fehler "Unerwarteter Inhalt statt der Traefik-Konfiguration ($adresse)."; }
    chmod 0644 "$ziel.neu"
    mv "$ziel.neu" "$ziel"
}

# ---------------------------------------------------------------------------------------------------------------
# 4. Netz und .env

host_ip() {
    local ip
    iproute_noetig ip
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
    [ -n "$ip" ] || fehler "Keine Standardroute gefunden: Die Adresse des Servers lässt sich nicht bestimmen."
    printf '%s\n' "$ip"
}

ip_zahl() {
    local a b c d
    IFS=. read -r a b c d <<<"$1"
    printf '%s' $(((a << 24) | (b << 16) | (c << 8) | d))
}

# Erstes 172.30.x.0/24, das sich mit keiner Route und keiner Adresse des Servers überschneidet; gibt „172.30.x“ aus.
freies_netz() {
    local netze=() z n laenge l maske netz x kand
    local -a belegt=()
    iproute_noetig ip
    while read -r z; do
        n=$(awk '{ if ($1 ~ /^[0-9]+\./) print $1; else if ($2 ~ /^[0-9]+\./) print $2 }' <<<"$z")
        [ -n "$n" ] && netze+=("$n")
    done < <(ip -4 route show 2>/dev/null)
    while read -r z; do
        n=$(awk '{ for (i = 1; i < NF; i++) if ($i == "inet") { print $(i + 1); exit } }' <<<"$z")
        [ -n "$n" ] && netze+=("$n")
    done < <(ip -4 -o addr show 2>/dev/null)
    for n in "${netze[@]}"; do
        laenge=32
        [[ $n == */* ]] && laenge=${n#*/}
        n=${n%/*}
        [[ $n =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
        l=$((laenge < 24 ? laenge : 24))
        maske=$(((0xFFFFFFFF << (32 - l)) & 0xFFFFFFFF))
        [ "$l" = 0 ] && maske=0
        netz=$(ip_zahl "$n")
        for x in $(seq 0 255); do
            kand=$(((172 << 24) | (30 << 16) | (x << 8)))
            [ $((kand & maske)) = $((netz & maske)) ] && belegt[x]=1
        done
    done
    for x in $(seq 0 255); do
        if [ -z "${belegt[x]:-}" ]; then
            printf '172.30.%s\n' "$x"
            return 0
        fi
    done
    fehler "Kein freies Netz 172.30.x.0/24 gefunden."
}

geheimnis() {
    od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
}

# Wert eines Schlüssels aus .env (Format wie agent.py: KEY=wert oder KEY='wert'); leer, wenn er fehlt
env_wert() {
    local datei="$CME_ZIEL/.env" z
    [ -f "$datei" ] || return 0
    z=$(grep -E "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=" "$datei" | tail -n 1) || true
    z=${z#*=}
    z=$(sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' <<<"$z")
    if [ "${#z}" -ge 2 ] && { [[ $z == \'*\' ]] || [[ $z == \"*\" ]]; }; then
        z=${z:1:${#z}-2}
    else
        z=$(sed -e 's/[[:space:]][[:space:]]*#.*$//' <<<"$z")
    fi
    printf '%s' "$z"
}

env_hat() {
    [ -f "$CME_ZIEL/.env" ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=" "$CME_ZIEL/.env"
}

# Zeile wie agent._wert_schreiben: ohne Hochkommas, wenn nur unkritische Zeichen, sonst in einfachen Hochkommas
env_zeile() {
    local k=$1 v=$2
    case "$v" in *$'\n'* | *$'\r'* | *"'"*) fehler "Ungültiger Wert für $k" ;; esac
    if [[ $v =~ ^[A-Za-z0-9_.,:/@+%=-]*$ ]]; then
        printf '%s=%s\n' "$k" "$v"
    else
        printf "%s='%s'\n" "$k" "$v"
    fi
}

# schreibe_env <IMAGE_TAG> <HOST_IP> <NETZ>: legt <CME_ZIEL>/.env an (Rechte 0600). Gibt es sie schon, bleiben alle
# vorhandenen Werte unverändert, nur fehlende Schlüssel kommen ans Ende.
schreibe_env() {
    local tag=$1 host=$2 netz=$3 datei="$CME_ZIEL/.env" k neu
    mkdir -p "$CME_ZIEL"
    local schluessel=(IMAGE_PREFIX IMAGE_TAG CME_ZIEL HOST_IP NETZ SIP_DOMAIN WEB_PORT COMPOSE_PROFILES
                      AMI_SECRET CME_SECRET_KEY AGENT_TOKEN TRAEFIK_IMAGE)
    declare -A wert=(
        [IMAGE_PREFIX]=${IMAGE_PREFIX:-$STANDARD_PREFIX} [IMAGE_TAG]=$tag [CME_ZIEL]=$CME_ZIEL [HOST_IP]=$host
        [NETZ]=$netz [SIP_DOMAIN]=$host [WEB_PORT]=${WEB_PORT:-8080} [COMPOSE_PROFILES]=""
    )
    neu=$(umask 077; mktemp "$CME_ZIEL/.env.XXXXXX")
    if [ -f "$datei" ]; then
        cat "$datei" >"$neu"
        [ -z "$(tail -c 1 "$datei")" ] || printf '\n' >>"$neu"
    else
        printf '# Anlage ohne CME - geschrieben von install.sh, gepflegt vom Dienste-Agent. Enthaelt Geheimnisse.\n' >"$neu"
    fi
    for k in "${schluessel[@]}"; do
        env_hat "$k" && continue
        case "$k" in
            AMI_SECRET | CME_SECRET_KEY | AGENT_TOKEN) env_zeile "$k" "$(geheimnis)" >>"$neu" ;;
            # Testhilfe (Traefik aus einer lokalen Registry): nur wenn gesetzt, sonst gilt das feste Tag der Compose-Datei
            TRAEFIK_IMAGE) [ -z "${TRAEFIK_IMAGE:-}" ] || env_zeile "$k" "$TRAEFIK_IMAGE" >>"$neu" ;;
            IMAGE_TAG | HOST_IP | NETZ | SIP_DOMAIN)
                [ -n "${wert[$k]}" ] || { rm -f "$neu"; fehler "Wert für $k fehlt."; }
                env_zeile "$k" "${wert[$k]}" >>"$neu" ;;
            *) env_zeile "$k" "${wert[$k]}" >>"$neu" ;;
        esac
    done
    chmod 0600 "$neu"
    mv "$neu" "$datei"
}

version_schreiben() {
    [ -f "$CME_ZIEL/version" ] && return 0
    printf '%s\n%s\n' "$1" "$(date -Iseconds)" >"$CME_ZIEL/.version.neu"
    chmod 0644 "$CME_ZIEL/.version.neu"
    mv "$CME_ZIEL/.version.neu" "$CME_ZIEL/version"
}

# Ordner des Dienste-Agents: Sicherungen (mit .env, also allen Geheimnissen) und Auftragsdaten nur für root,
# auch wenn es sie schon gibt.
agent_ordner() {
    install -d -m 0700 "$CME_ZIEL/sicherungen" "$CME_ZIEL/agent"
    chmod 0700 "$CME_ZIEL/sicherungen" "$CME_ZIEL/agent"
    find "$CME_ZIEL/sicherungen" -maxdepth 1 -type f -exec chmod 0600 {} +
}

# Wartet oder läuft beim Dienste-Agent ein Auftrag (Update, Zurück, Sicherung), nichts anfassen: Beide würden
# zugleich Compose-Datei, .env und Dienste ändern. Ein alter Stand zählt nur, solange der Agent läuft.
pruefe_agent_auftrag() {
    local datei="$CME_ZIEL/agent/auftraege.json"
    [ -f "$datei" ] || return 0
    command -v docker >/dev/null 2>&1 || return 0
    [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJEKT" \
        --filter label=com.docker.compose.service=agent 2>/dev/null)" ] || return 0
    grep -Eq '"zustand": "(läuft|wartet)"' "$datei" || return 0
    fehler "Der Dienste-Agent führt gerade einen Auftrag aus (Update, Zurück oder Sicherung). Bitte das Ende abwarten (Tab Anlage, Karte „Dienste und Updates“) und install.sh dann erneut starten."
}

# ---------------------------------------------------------------------------------------------------------------
# 5. Einmal-Passwort

# 12 Zeichen aus einem Alphabet ohne Verwechsler (0/O, 1/l/I)
einmal_passwort() {
    local zufall=""
    while [ "${#zufall}" -lt 12 ]; do
        zufall+=$(head -c 512 /dev/urandom | LC_ALL=C tr -dc "$ALPHABET")
    done
    printf '%s\n' "${zufall:0:12}"
}

# Legt das Einmal-Passwort im Volume config ab (cme-web: /data/asterisk/einmal-passwort, 0640, uid 10001) und gibt
# das gültige aus. Gibt es die Datei schon, bleibt sie (Ausgabe: ihr Inhalt); gibt es schon eine Datenbank von
# cme-web ohne die Datei, ist das Passwort längst gesetzt (keine Ausgabe).
einmal_passwort_ablegen() {
    local volume="${PROJEKT}_config" bild neu
    neu=$(einmal_passwort)
    bild="$(env_wert IMAGE_PREFIX)/cme-web:$(env_wert IMAGE_TAG)"
    if ! docker volume inspect "$volume" >/dev/null 2>&1; then
        docker volume create --label "com.docker.compose.project=$PROJEKT" --label com.docker.compose.volume=config \
            "$volume" >/dev/null || fehler "Volume $volume lässt sich nicht anlegen."
    fi
    docker run --rm -i --network none --user 0 -v "$volume:/data/asterisk" --entrypoint sh "$bild" -c '
        set -e
        d=/data/asterisk
        if [ -s "$d/einmal-passwort" ]; then cat "$d/einmal-passwort"; exit 0; fi
        [ -e "$d/cme-web.db" ] && exit 0
        umask 027
        cat >"$d/.einmal-passwort.neu"
        chown 10001:10001 "$d" "$d/.einmal-passwort.neu"
        chmod 0640 "$d/.einmal-passwort.neu"
        mv "$d/.einmal-passwort.neu" "$d/einmal-passwort"
        cat "$d/einmal-passwort"' <<<"$neu" || fehler "Das Einmal-Passwort lässt sich nicht ablegen."
}

# ---------------------------------------------------------------------------------------------------------------
# 6. Start

compose() {
    docker compose -p "$PROJEKT" --project-directory "$CME_ZIEL" -f "$CME_ZIEL/docker-compose.yml" "$@" </dev/null
}

ist_privat() {
    case "$1" in
        10.* | 192.168.* | 172.1[6-9].* | 172.2[0-9].* | 172.3[01].* | 100.6[4-9].* | 100.[7-9][0-9].* | 100.1[01][0-9].* | 100.12[0-7].*) return 0 ;;
    esac
    return 1
}

gesund_warten() {
    local url=$1 i
    for ((i = 0; i < GESUND_WARTEN / 5; i++)); do
        curl -fsS -o /dev/null --max-time 4 "$url" 2>/dev/null && return 0
        sleep 5
    done
    return 1
}

TEE_PID=""

# Am Ende (auch bei Abbruch) die Ausgabe zurückstellen und auf tee warten: sonst landen die letzten Zeilen
# (Einmal-Passwort) hinter dem Prompt oder fehlen im Protokoll.
protokoll_schliessen() {
    local rc=$?
    if [ -n "$TEE_PID" ]; then
        exec 1>&3 2>&4 3>&- 4>&-
        wait "$TEE_PID" 2>/dev/null || true
    fi
    exit "$rc"
}

main() {
    mkdir -p "$(dirname "$CME_LOG")"
    (umask 077; touch "$CME_LOG")
    chmod 0600 "$CME_LOG"          # enthält das Einmal-Passwort
    exec 3>&1 4>&2
    exec > >(tee -a "$CME_LOG") 2>&1
    TEE_PID=$!
    trap protokoll_schliessen EXIT
    meldung "== Installation der Anlage, $(date -Iseconds) =="

    pruefe_system
    mkdir -p "$CME_ZIEL"
    chmod 0755 "$CME_ZIEL"
    exec 9>"$CME_ZIEL/.install.lock"
    flock -n 9 || fehler "install.sh läuft bereits (Sperre $CME_ZIEL/.install.lock). Bitte das Ende abwarten."
    pruefe_agent_auftrag
    if [ -f "$CME_ZIEL/.env" ]; then
        pruefe_ressourcen warnen
    else
        pruefe_ressourcen
    fi
    fremdes_docker              # vor apt-get: bei fremdem Docker nichts installieren
    hilfsprogramme
    pruefe_ports
    docker_installieren
    IMAGE_PREFIX=${IMAGE_PREFIX:-$(env_wert IMAGE_PREFIX)}
    IMAGE_PREFIX=${IMAGE_PREFIX:-$STANDARD_PREFIX}
    local tag host netz web_port passwort
    tag=$(env_wert IMAGE_TAG)
    if [ -n "$tag" ]; then
        meldung "Vorhandene Version: ${tag:0:7} (Updates macht die Verwaltung)."
    else
        tag=$(waehle_version)
        meldung "Version: ${tag:0:7}"
    fi
    [ -f "$CME_ZIEL/docker-compose.yml" ] || compose_holen "$tag"
    if [ -d "$CME_ZIEL/traefik/traefik.yml" ] && [ ! -L "$CME_ZIEL/traefik/traefik.yml" ]; then
        # Ordner statt Datei: legt Docker an, wenn traefik ohne die Datei gestartet wurde (Update von B1 durch den
        # Agent von B1); der Container hängt ihn dann ein, deshalb unten up -d mit --force-recreate für traefik
        rm -rf "$CME_ZIEL/traefik/traefik.yml"
        TRAEFIK_NEU_ERZEUGEN=1
    fi
    if [ ! -f "$CME_ZIEL/traefik/traefik.yml" ] && grep -q '^  traefik:' "$CME_ZIEL/docker-compose.yml"; then
        traefik_holen "$tag"      # Stände vor B2 (Compose-Datei ohne Dienst traefik) brauchen sie nicht
    fi
    host=$(env_wert HOST_IP)
    [ -n "$host" ] || host=$(host_ip)
    netz=$(env_wert NETZ)
    [ -n "$netz" ] || netz=$(freies_netz)
    schreibe_env "$tag" "$host" "$netz"
    version_schreiben "$tag"
    agent_ordner
    meldung "Anlage in $CME_ZIEL, Netz $netz.0/24, Adresse $host"

    meldung "Lade die Images …"
    compose pull || fehler "Die Images lassen sich nicht laden."
    passwort=$(einmal_passwort_ablegen)
    meldung "Starte die Anlage …"
    compose up -d --remove-orphans || fehler "Die Anlage lässt sich nicht starten ('docker compose -p $PROJEKT ps' zeigt den Stand)."
    if [ "${TRAEFIK_NEU_ERZEUGEN:-0}" = 1 ]; then
        compose up -d --force-recreate --no-deps traefik || fehler "Traefik lässt sich nicht neu erzeugen ('docker compose -p $PROJEKT logs traefik')."
    fi
    web_port=$(env_wert WEB_PORT)
    web_port=${web_port:-8080}
    meldung "Warte auf die Verwaltung (höchstens $((GESUND_WARTEN / 60)) min) …"
    gesund_warten "http://$host:$web_port/healthz" \
        || fehler "Die Verwaltung antwortet nicht. Protokoll: docker compose -p $PROJEKT logs web. Erneuter Aufruf von install.sh zeigt das Einmal-Passwort wieder."

    meldung ""
    meldung "Die Anlage läuft."
    if ist_privat "$host"; then
        meldung "  Verwaltung:    http://$host:$web_port"
    else
        meldung "  Verwaltung:    öffentliche Adresse $host – Zugriff per SSH-Tunnel:"
        meldung "                   ssh -L 8080:$host:$web_port <benutzer>@$host"
        meldung "                 dann im Browser http://localhost:8080 (Port $web_port in der Firewall des Anbieters"
        meldung "                 geschlossen lassen; von außen lehnt die Verwaltung ohne HTTPS ab)."
    fi
    if [ -n "$passwort" ]; then
        meldung "  Benutzer:      admin"
        meldung "  Einmal-Passwort: $passwort  (gilt bis zum Setzen eines eigenen Passworts)"
    else
        meldung "  Anmeldung mit dem eigenen Passwort (unverändert)."
    fi
    meldung "  Ports für Telefone und Apps (Firewall des Anbieters): TCP/UDP 5062, TCP/UDP 5080, UDP 40000-40399;"
    meldung "  für Zertifikat und Zugang von außen: TCP 80 und 443 (Traefik); sobald ein Zertifikat da ist"
    meldung "  TCP 5060 und 5061 (SIP über TCP und TLS) und UDP 5067 (SIP über UDP, am Router UDP 5060 → 5067)."
    meldung "  Protokoll dieser Installation: $CME_LOG (enthält das Einmal-Passwort)."
    meldung "  Bitte nach dem ersten Anmelden löschen: rm $CME_LOG"
}

NUR_ERLAUBT=(pruefe_system pruefe_ressourcen pruefe_ports waehle_version schreibe_env einmal_passwort freies_netz
             host_ip env_wert version_schreiben compose_holen traefik_holen einmal_passwort_ablegen docker_installieren hilfsprogramme)

if [ "${1:-}" = --nur ]; then
    f=${2:-}
    for erlaubt in "${NUR_ERLAUBT[@]}"; do
        if [ "$f" = "$erlaubt" ]; then
            shift 2
            "$f" "$@"
            exit 0
        fi
    done
    fehler "Unbekannte Funktion: $f"
fi
main "$@"
