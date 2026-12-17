# „Leerer Server“ für den Ende-zu-Ende-Test der Installation (tests/installation/los.sh): Debian 12 mit eigenem
# dockerd ohne systemd (privilegiert, Docker-in-Docker). Docker liegt schon da, damit install.sh im Test nichts aus
# dem Internet installiert; es findet Docker mit Compose und überspringt die Installation. Sonst nur, was install.sh
# sonst selbst nachinstallieren würde (iproute2, curl, python3), was dockerd braucht (iptables), und openssl für die
# Abläufe I10 (Zertifikat auf 443 und 5061) und die Test-CA für Pebble.
FROM docker:27.5.1-dind AS dind

FROM debian:12
RUN apt-get update -q \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
      ca-certificates curl openssl python3 iproute2 iptables procps kmod \
 && rm -rf /var/lib/apt/lists/*
COPY --from=dind /usr/local/bin/containerd /usr/local/bin/containerd-shim-runc-v2 /usr/local/bin/ctr \
     /usr/local/bin/dind /usr/local/bin/docker /usr/local/bin/docker-init /usr/local/bin/docker-proxy \
     /usr/local/bin/dockerd /usr/local/bin/runc /usr/local/bin/
COPY --from=dind /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/
# dockerd im Hintergrund (Protokoll /var/log/dockerd.log), Registry des Tests ohne TLS: DOCKER_REGISTRY=<ip>:<port>
CMD ["sh", "-c", "dind dockerd --insecure-registry \"$DOCKER_REGISTRY\" >/var/log/dockerd.log 2>&1 & exec sleep infinity"]
