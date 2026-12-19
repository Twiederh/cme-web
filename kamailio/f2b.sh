#!/bin/sh
# fail2ban für die Web-Ports 80/443 (Jail cme-web): Fehlversuche aus fehlversuche.py ("F2B: … von <IP>").
#   . f2b.sh; f2b_web <Datei> <ignoreip>   ergänzt das Jail im fail2ban des SIP-Servers (entrypoint.sh)
#   f2b.sh dienst                          eigener Dienst (Stack push-zentrale): Datei F2B_DATEI, Stand für die
#                                          Oberfläche alle 10 s als sperren.json daneben (f2b_stand.py)
# Gesperrt wird vor DNAT (prerouting, -150), damit es auch für von Docker veröffentlichte Ports gilt: Die laufen
# durch forward, nicht durch input. Eigene Tabelle inet cme-web-f2b, IPv4 und IPv6.
# Entsperren: fail2ban-client set cme-web unbanip <IP>
F2B_WEB_LOG=${F2B_WEB_LOG:-/run/cme-f2b-web.log}

f2b_web() {
  : > "$F2B_WEB_LOG"
  # über eine eigene Datei: die Quelle entsteht erst beim ersten Fehlversuch, fail2ban startet ohne sie nicht
  tail -n0 -F "$1" >> "$F2B_WEB_LOG" 2>/dev/null &
  cat > /etc/fail2ban/filter.d/cme-web.conf <<'F2BF'
[Definition]
failregex = ^.*F2B: .* von <HOST>$
ignoreregex =
datepattern = {NONE}
F2BF
  cat > /etc/fail2ban/jail.d/cme-web.local <<F2BJ
[cme-web]
enabled = true
backend = polling
filter = cme-web
logpath = $F2B_WEB_LOG
maxretry = ${F2B_WEB_MAXRETRY:-20}
findtime = ${F2B_WEB_FINDTIME:-10m}
bantime = ${F2B_WEB_BANTIME:-1h}
bantime.increment = true
bantime.maxtime = 4w
ignoreip = $2
action = nftables[type=multiport, actname=nft-web, name=cme-web, table=cme-web-f2b, chain_hook=prerouting, chain_priority=-150, blocktype=drop, port="80,443", protocol=tcp]
F2BJ
}

# Datei klein halten (fail2ban merkt das Kürzen und liest von vorn)
f2b_web_kuerzen() {
  if [ -f "$F2B_WEB_LOG" ] && [ "$(wc -c < "$F2B_WEB_LOG")" -gt 1048576 ]; then : > "$F2B_WEB_LOG"; fi
}

if [ "${1:-}" = dienst ]; then
  set -eu
  if [ "${F2B:-1}" != 1 ]; then echo "fail2ban: aus (F2B=${F2B})"; exec sleep infinity; fi
  nft list tables >/dev/null 2>&1 || { echo "fail2ban: nftables nicht erlaubt (im Stack cap_add: NET_ADMIN setzen)" >&2; exit 1; }
  mkdir -p /run/fail2ban /data/fail2ban
  rm -f /run/fail2ban/* /etc/fail2ban/jail.d/*.conf /etc/fail2ban/jail.d/*.local
  printf '[Definition]\nlogtarget = STDERR\ndbfile = /data/fail2ban/fail2ban.sqlite3\ndbpurgeage = 7d\n' > /etc/fail2ban/fail2ban.local
  f2b_web "${F2B_DATEI:?F2B_DATEI = Datei mit den Fehlversuchen}" \
    "127.0.0.1/8 ::1 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 ${F2B_IGNOREIP:-}"
  fail2ban-client -t >/dev/null || exit 1
  echo "fail2ban an – ${F2B_WEB_MAXRETRY:-20} Fehlversuche in ${F2B_WEB_FINDTIME:-10m} sperren TCP 80,443 für ${F2B_WEB_BANTIME:-1h}"
  fail2ban-server -f -x &
  PID=$!
  trap 'fail2ban-client stop >/dev/null 2>&1 || true; wait $PID || true; exit 0' TERM INT
  STAND=$(dirname "$F2B_DATEI")/sperren.json
  GEMELDET=0
  while kill -0 $PID 2>/dev/null; do
    sleep 10 &
    wait $! || true
    f2b_web_kuerzen
    if ! python3 /usr/local/bin/f2b_stand.py --datei "$STAND" "web=$F2B_DATEI" 2>/dev/null && [ $GEMELDET = 0 ]; then
      GEMELDET=1
      echo "fail2ban: $STAND nicht beschreibbar, die Oberfläche zeigt keine Sperren (Volume fehlversuche ohne :ro einbinden)" >&2
    fi
  done
  exit 1
fi
