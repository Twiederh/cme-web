#!/bin/sh
# rtpengine für CME Phone: Schnittstelle "int" (LAN-IP des Docker-Hosts), Steuerung nur lokal.
# Mit SIP_PUBLIC_IP bzw. SIP_GW_NAME zusätzlich "ext": gleiche LAN-IP, im SDP aber die öffentliche Adresse
# (Anrufe aus dem Internet, Portweiterleitung UDP RTP_PORTS am Router). Kamailio wählt sie mit direction=ext.
set -eu

: "${HOST_IP:?HOST_IP = LAN-IP des Docker-Hosts setzen}"
PORTS="${RTP_PORTS:-40000-40199}"
NG_PORT="${RTPENGINE_NG_PORT:-2223}"
LOG_LEVEL="${RTPENGINE_LOG_LEVEL:-6}"

# Öffentliche Adresse: fest (SIP_PUBLIC_IP) oder SIP_GW_NAME über einen öffentlichen DNS-Server
# (intern zeigt der Name auf den Docker-Host)
public_ip() {
  if [ -n "${SIP_PUBLIC_IP:-}" ]; then echo "$SIP_PUBLIC_IP"; return; fi
  [ -n "${SIP_GW_NAME:-}" ] && [ -n "${SIP_PUBLIC_DOMAIN:-}" ] || return 0
  dig +short +time=3 +tries=2 @"${PUBLIC_DNS:-1.1.1.1}" A "$SIP_GW_NAME" 2>/dev/null \
    | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | head -1 || true
}
PUB=$(public_ip)
set -- --interface="int/${HOST_IP}"
if [ -n "$PUB" ]; then
  set -- "$@" --interface="ext/${HOST_IP}!${PUB}"
fi

# Standorte (STANDORTE=1): Schnittstelle "tunnel" an cme-wg (${WG_NETZ}.1, Dienst wg) für Geräte und Leitungen hinter
# den Standort-Proxys; Kamailio wählt sie mit direction=tunnel. Bis WG_WARTEN (30) s auf die Adresse warten; kommt sie
# später, beendet sich rtpengine dann (Docker startet neu, dann mit "tunnel").
WG_IP=""
TUN=""
WG_WARTET=0
# hostname -I statt ip (iproute2 fehlt im Image)
wg_da() { hostname -I 2>/dev/null | tr ' ' '\n' | grep -qx "$WG_IP"; }
if [ "${STANDORTE:-}" = 1 ]; then
  command -v hostname >/dev/null 2>&1 || {
    echo "rtpengine: hostname fehlt im Image - Tunneladresse nicht prüfbar, STANDORTE=1 geht so nicht" >&2; exit 1; }
  WG_NETZ="${WG_NETZ:-10.99.0}"
  printf '%s\n' "$WG_NETZ" | grep -Eq '^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){2}$' || {
    echo "rtpengine: WG_NETZ=$WG_NETZ ungültig: genau drei Stellen 0–255, z. B. 10.99.0" >&2; exit 1; }
  WG_IP="$WG_NETZ.1"
  i=0
  until wg_da || [ "$i" -ge "${WG_WARTEN:-30}" ]; do sleep 1; i=$((i + 1)); done
  if wg_da; then
    set -- "$@" --interface="tunnel/${WG_IP}"
    TUN="$WG_IP"
  else
    WG_WARTET=1
    echo "rtpengine: WARNUNG Tunneladresse $WG_IP fehlt (Dienst wg?) - zunächst ohne Schnittstelle tunnel" >&2
  fi
fi

echo "rtpengine: ${HOST_IP}${PUB:+, nach draußen als $PUB}${TUN:+, Standorte über $TUN}, RTP ${PORTS}, Steuerung 127.0.0.1:${NG_PORT}"
rtpengine --foreground --log-stderr \
  --table=-1 \
  "$@" \
  --listen-ng="127.0.0.1:${NG_PORT}" \
  --port-min="${PORTS%-*}" --port-max="${PORTS#*-}" \
  --log-level="${LOG_LEVEL}" \
  --timeout=60 --silent-timeout=21600 --final-timeout=43200 \
  --delete-delay=5 &
RPID=$!
trap 'kill -TERM $RPID 2>/dev/null; wait $RPID; exit 0' TERM INT

# Öffentliche Adresse geändert (ohne SIP_PUBLIC_IP): neu starten, damit das SDP stimmt
while kill -0 $RPID 2>/dev/null; do
  if [ "$WG_WARTET" = 1 ]; then
    sleep 20 &
  else
    sleep 300 &
  fi
  wait $! || true
  if [ "$WG_WARTET" = 1 ] && wg_da; then
    echo "rtpengine: Tunneladresse $WG_IP ist da - Neustart mit Schnittstelle tunnel"
    kill -TERM $RPID 2>/dev/null; wait $RPID || true
    exit 1
  fi
  if [ -z "${SIP_PUBLIC_IP:-}" ] && [ -n "$PUB" ]; then
    NEW=$(public_ip)
    if [ -n "$NEW" ] && [ "$NEW" != "$PUB" ]; then
      echo "rtpengine: öffentliche Adresse jetzt $NEW (vorher $PUB) - Neustart"
      kill -TERM $RPID 2>/dev/null; wait $RPID || true
      exit 1
    fi
  fi
done
wait $RPID
