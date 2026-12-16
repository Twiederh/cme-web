# Version „kaputt“ für den Ende-zu-Ende-Test (tests/installation/los.sh, Ablauf I6): cme-web aus dem Repo, aber
#  - der Start ändert die Daten (wie eine missglückte Migration) und endet mit Exit 1, /healthz kommt nie;
#  - ohne tar: Spielte der Agent die Sicherung mit diesem Image ein, scheiterte das Zurück.
ARG BASIS=cmeinst-web
FROM ${BASIS}
USER root
RUN rm -f /usr/bin/tar
USER cme
COPY kaputt.py /app/kaputt.py
CMD ["python", "/app/kaputt.py"]
