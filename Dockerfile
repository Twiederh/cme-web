# lego (ACME-Client mit DNS-Challenge, Tab Softphone → Zertifikat): statisches Go-Programm aus dem offiziellen Image
FROM goacme/lego:v4.21.0 AS lego
RUN cp "$(command -v lego || echo /lego)" /lego-bin

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CME_LISTEN=0.0.0.0 \
    CME_WEB_PORT=8080

WORKDIR /app
# ffmpeg rechnet hochgeladene Klingeltoene ins Cisco-Format um, Ghostscript PDFs in Fax-TIFFs
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ghostscript \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt \
 && useradd --system --uid 10001 --create-home cme \
 && mkdir -p /data/push && chown cme /data/push

COPY --from=lego /lego-bin /usr/local/bin/lego
COPY *.py ./
COPY static ./static
COPY jigasi_g722 ./jigasi_g722

USER cme
EXPOSE 8080 8081

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"

CMD ["python", "cme_web.py"]
