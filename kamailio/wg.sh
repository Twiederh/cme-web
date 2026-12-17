#!/bin/sh
# Dienst wg: WireGuard-Tunnel zwischen der Zentrale und den Standort-Proxys (Kamailio-Image, Host-Netz, NET_ADMIN).
#   wg.sh zentrale   cme-wg = ${WG_NETZ}.1/24, UDP 51820, Peers aus ${WG_DATA}/peers.conf (schreibt cme-web)
#   wg.sh standort   cme-wg = Tunneladresse aus ${WG_DATA}/standort.json (Kopplung), ein Peer: die Zentrale;
#                    dazu standort_abruf.py (Notruf-Daten von der Zentrale, alle 60 s)
# Beide übernehmen Änderungen alle 10 s per wg syncconf. Die Schlüssel entstehen beim ersten Start im Volume
# (private.key 0600, public.key); die Zentrale legt den öffentlichen Schlüssel zusätzlich als zentrale.pub für cme-web ab
# und schreibt in jedem Takt status.json (letzter Handshake je Peer) für cme-web.
# cme-wg und die nft-Tabelle bleiben beim Anhalten stehen: Wird der Dienst neu erzeugt (Update, Einstellung), läuft der
# Tunnel im Kernel weiter, und der nächste Start übernimmt das eigene cme-wg. Entfernt werden beide nur an der Zentrale
# ohne Standorte. Im Tunnel kommt nur SIP (TCP 5060) und RTP (UDP RTP_PORTS) an, weitergeleitet wird nichts.
set -eu

ROLLE="${1:-zentrale}"
WG_DATA="${WG_DATA:-/data/push/wg}"
WG_NETZ="${WG_NETZ:-10.99.0}"
WG_IF=cme-wg
WG_PORT=51820
TAKT="${WG_TAKT:-10}"
CONF=/run/cme-wg.conf
RTP_PORTS="${RTP_PORTS:-40000-40199}"   # Bereich der rtpengine dieser Rolle (wie rtpengine/entrypoint.sh)

log() { echo "wg: $*"; }

case "$ROLLE" in zentrale|standort) ;; *) log "Rolle $ROLLE unbekannt (zentrale oder standort)"; exit 2 ;; esac
# WG_NETZ: genau drei Oktette 0–255 (das vierte vergeben Zentrale .1 und cme-web für die Standorte)
netz_ok() {
  printf '%s\n' "$1" | grep -Eq '^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){2}$'
}
netz_ok "$WG_NETZ" || { log "WG_NETZ=$WG_NETZ ungültig: genau drei Stellen 0–255, z. B. 10.99.0"; exit 2; }
printf '%s\n' "$RTP_PORTS" | grep -Eq '^[0-9]{1,5}-[0-9]{1,5}$' || { log "RTP_PORTS=$RTP_PORTS ungültig, z. B. 40000-40199"; exit 2; }

# Gehört cme-wg uns? Nur dann wird es gelöscht oder neu angelegt: Im Host-Netz könnte ein fremdes liegen.
# (Nicht wg0: so heißt oft ein eigenes VPN des Betreibers.)
unser_if() {
  [ -s "$WG_DATA/private.key" ] && [ "$(wg show "$WG_IF" private-key 2>/dev/null)" = "$(cat "$WG_DATA/private.key")" ]
}
# cme-wg ohne privaten Schlüssel: Rest eines abgebrochenen Starts (zwischen "ip link add" und syncconf), gilt als eigen
rest_ohne_schluessel() {
  [ "$(wg show "$WG_IF" private-key 2>/dev/null)" = "(none)" ]
}
if_weg() {
  if ip link show "$WG_IF" >/dev/null 2>&1; then
    if unser_if || rest_ohne_schluessel; then ip link del "$WG_IF"; log "$WG_IF entfernt"
    else log "$WG_IF gehört nicht zu diesem Dienst, bleibt unberührt"; return 1; fi
  fi
}

if [ "$ROLLE" = zentrale ] && [ "${STANDORTE:-}" != 1 ]; then
  # Installation ohne Standorte: nichts tun. Exit 0, restart: on-failure startet den Dienst nicht neu.
  if_weg || true
  nft delete table inet cme-wg 2>/dev/null || true
  log "keine Standorte (STANDORTE nicht 1), Dienst ruht"
  exit 0
fi

schluessel() {
  # Ordner gehört dem Besitzer des Volumes (cme-web, uid 10001), sonst kann cme-web peers.conf nicht schreiben
  if [ ! -d "$WG_DATA" ]; then
    mkdir -p "$WG_DATA"
    chown "$(stat -c %u:%g "$(dirname "$WG_DATA")")" "$WG_DATA"
  fi
  if [ ! -s "$WG_DATA/private.key" ]; then
    (umask 077 && wg genkey >"$WG_DATA/.private.key.tmp") && mv "$WG_DATA/.private.key.tmp" "$WG_DATA/private.key"
    log "neues Schlüsselpaar erzeugt"
  fi
  chmod 600 "$WG_DATA/private.key"
  wg pubkey <"$WG_DATA/private.key" >"$WG_DATA/.public.key.tmp" && mv "$WG_DATA/.public.key.tmp" "$WG_DATA/public.key"
  chmod 644 "$WG_DATA/public.key"
}

# Genau diese IPv4-Adresse an cme-wg; eine gleiche bleibt unberührt (bestehende Verbindungen laufen weiter)
adresse_setzen() {   # $1 = Adresse mit /24
  ip addr replace "$1" dev "$WG_IF"
  for a in $(ip -4 -o addr show dev "$WG_IF" | awk '{print $4}'); do
    [ "$a" = "$1" ] || ip addr del "$a" dev "$WG_IF"
  done
}

anlegen() {   # $1 = eigene Adresse mit /24
  if ip link show "$WG_IF" >/dev/null 2>&1; then
    if unser_if; then
      # vom vorigen Lauf (Dienst neu erzeugt): weiterbenutzen, Peers gleicht syncconf ab, der Tunnel bleibt stehen
      adresse_setzen "$1"
      ip link set "$WG_IF" up
      log "$WG_IF mit $1 übernommen"
      return
    fi
    if rest_ohne_schluessel; then
      ip link del "$WG_IF"
      log "$WG_IF ohne Schlüssel (Rest eines abgebrochenen Starts) entfernt"
    else
      log "Abbruch: $WG_IF ist schon belegt (gehört nicht zu diesem Dienst)"
      exit 1
    fi
  fi
  ip link add "$WG_IF" type wireguard
  ip addr add "$1" dev "$WG_IF"
  ip link set "$WG_IF" up
  log "$WG_IF mit $1 angelegt"
}

# Filter für den Tunnel (beide Rollen, bei jedem Start neu): nichts von oder nach cme-wg weiterleiten (kein Weg von
# Standort zu Standort, keiner in Docker-Netze; Kamailio und rtpengine laufen im Host-Netz). Aus cme-wg nur Antworten,
# Ping, SIP (TCP 5060) und RTP (UDP RTP_PORTS) annehmen.
filter() {
  nft -f - <<EOF
table inet cme-wg
delete table inet cme-wg
table inet cme-wg {
  chain forward {
    type filter hook forward priority 0; policy accept;
    iifname "$WG_IF" drop
    oifname "$WG_IF" drop
  }
  chain input {
    type filter hook input priority 0; policy accept;
    iifname "$WG_IF" jump tunnel
  }
  chain tunnel {
    ct state established,related accept
    icmp type echo-request accept
    tcp dport 5060 accept
    udp dport $RTP_PORTS accept
    drop
  }
}
EOF
}

# Für cme-web (Statusseite, Mail): letzter Handshake je Peer (Epoche, 0 = nie), atomar, lesbar für uid 10001
status_schreiben() {
  hs=$(wg show "$WG_IF" latest-handshakes 2>/dev/null) || return 0
  {
    printf '{"zeit": %s, "peers": {' "$(date +%s)"
    printf '%s\n' "$hs" | awk '$1 ~ /^[A-Za-z0-9+\/]+=*$/ && $2 ~ /^[0-9]+$/ {printf "%s\"%s\": %s", (n++ ? ", " : ""), $1, $2}'
    printf '}}\n'
  } >"$WG_DATA/.status.json.tmp" && chmod 644 "$WG_DATA/.status.json.tmp" && mv "$WG_DATA/.status.json.tmp" "$WG_DATA/status.json"
}

# syncconf übernimmt nur geänderte Peers, bestehende Verbindungen bleiben
abgleichen() {   # $1 = Text der Peers
  (umask 077 && {
    printf '[Interface]\nPrivateKey = %s\n' "$(cat "$WG_DATA/private.key")"
    if [ "$ROLLE" = zentrale ]; then printf 'ListenPort = %s\n' "$WG_PORT"
    else
      # Standort: den einmal zufällig gewählten Port behalten. Ohne ListenPort bindet syncconf bei jedem Takt
      # einen neuen; die Zentrale schickte dann bis zum nächsten Paket des Standorts an den alten Port, Anfragen
      # der Zentrale (Anrufe an Telefone am Standort) gingen bis zu 10 s verloren.
      lp=$(wg show "$WG_IF" listen-port 2>/dev/null || true)
      case "$lp" in ''|0|*[!0-9]*) ;; *) printf 'ListenPort = %s\n' "$lp" ;; esac
    fi
    printf '\n%s\n' "$1"
  } >"$CONF.tmp") && mv "$CONF.tmp" "$CONF"
  wg syncconf "$WG_IF" "$CONF"
}

# Beim Anhalten bleiben cme-wg und die Tabelle stehen (siehe oben): Der Tunnel überbrückt das Neuerzeugen
beenden() {
  kill "${ABRUF:-}" 2>/dev/null || true
  log "beendet ($WG_IF bleibt)"
  exit 0
}
trap beenden INT TERM

schluessel
# Gehört cme-wg einem anderen Dienst, nichts daran ändern, auch nicht die Filter (anlegen prüft es noch einmal)
if ip link show "$WG_IF" >/dev/null 2>&1 && ! unser_if && ! rest_ohne_schluessel; then
  log "Abbruch: $WG_IF ist schon belegt (gehört nicht zu diesem Dienst)"
  exit 1
fi
filter

if [ "$ROLLE" = zentrale ]; then
  anlegen "$WG_NETZ.1/24"
  # erst mit cme-wg: cme-web koppelt Standorte nur, wenn der Tunnel der Zentrale steht
  cp "$WG_DATA/public.key" "$WG_DATA/.zentrale.pub.tmp" && mv "$WG_DATA/.zentrale.pub.tmp" "$WG_DATA/zentrale.pub"
  alt=""
  while :; do
    peers=$(cat "$WG_DATA/peers.conf" 2>/dev/null || true)       # fehlt = keine Peers
    if abgleichen "$peers"; then
      if [ "$peers" != "$alt" ]; then log "Peers übernommen ($(printf '%s\n' "$peers" | grep -c '^\[Peer\]' || true))"; alt=$peers; fi
    else
      log "Peers nicht übernommen (peers.conf fehlerhaft?)"
    fi
    status_schreiben || log "status.json nicht geschrieben"
    sleep "$TAKT" &
    wait $! || true
  done
fi

# --- Standort ---
standort_lesen() {
  # Prüft die Werte, bevor sie in Befehle und die Konfiguration gehen; Ausgabe: wg_ip zentrale_pub zentrale_wg_ip endpunkt
  python3 - "$WG_DATA/standort.json" <<'PY'
import json, re, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    assert isinstance(d, dict)
except (OSError, ValueError, AssertionError):
    sys.exit("standort.json: kein gültiges JSON")
ip = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
werte = [d.get("wg_ip"), d.get("zentrale_pub"), d.get("zentrale_wg_ip"), d.get("endpunkt")]
muster = [ip, r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=", ip, r"[A-Za-z0-9.-]+:[0-9]{1,5}"]
if not all(isinstance(w, str) and re.fullmatch(m, w) for w, m in zip(werte, muster)):
    sys.exit("standort.json: Werte ungültig")
print(*werte)
PY
}

log "öffentlicher Schlüssel liegt in $WG_DATA/public.key; warte auf $WG_DATA/standort.json (Kopplung)"
gemeldet=""
until [ -s "$WG_DATA/standort.json" ] && werte=$(standort_lesen 2>&1); do
  if [ -s "$WG_DATA/standort.json" ] && [ "$werte" != "$gemeldet" ]; then log "$werte"; gemeldet=$werte; fi
  sleep 2 & wait $! || true
done
chmod 600 "$WG_DATA/standort.json"
# shellcheck disable=SC2086
set -- $werte
WG_IP=$1
anlegen "$WG_IP/24"
alt=""
while :; do
  if werte=$(standort_lesen 2>&1); then
    # shellcheck disable=SC2086
    set -- $werte
    if [ "$1" != "$WG_IP" ]; then          # neue Tunneladresse nach erneuter Kopplung
      adresse_setzen "$1/24" && WG_IP=$1
      log "Tunneladresse jetzt $WG_IP"
    fi
    if abgleichen "$(printf '[Peer]\n# Zentrale\nPublicKey = %s\nEndpoint = %s\nAllowedIPs = %s/32\nPersistentKeepalive = 25\n' "$2" "$4" "$3")"; then
      if [ "$werte" != "$alt" ]; then log "Zentrale $4 ($3), eigene Adresse $WG_IP"; alt=$werte; fi
    else
      log "Peer Zentrale nicht übernommen (Endpunkt $4 nicht auflösbar?)"
    fi
  else
    log "$werte"
  fi
  # Abruf der Notruf-Daten läuft daneben; stirbt er, startet er beim nächsten Takt neu
  if [ -z "${ABRUF:-}" ] || ! kill -0 "$ABRUF" 2>/dev/null; then
    WG_DATA="$WG_DATA" python3 -u /usr/local/bin/standort_abruf.py &
    ABRUF=$!
  fi
  sleep "$TAKT" &
  wait $! || true
done
