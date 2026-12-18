"""Attrappe des zentralen Push-Dienstes (Abläufe RP): nimmt Pushes an und merkt sie sich, statt sie an APNs zu geben.
GET /health, GET /v1/ich (Name der Installation), POST /v1/push, POST /v1/abmelden, POST /v1/erreichbar wie die
Zentrale (push-relay/zentrale.py); GET /pushes liefert die gemerkten Pushes (ohne Schlüssel), DELETE /pushes leert sie.
Keine Prüfung des Schlüssels außer dem Format: die Testanlage hat nur diese eine Installation."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RE_SCHLUESSEL = re.compile(r"^Bearer cpz1\.[0-9a-f]{8}\.[A-Za-z0-9_-]{43}$")
PUSHES: list[dict] = []
SPERRE = threading.Lock()


class Dienst(BaseHTTPRequestHandler):
    def _antwort(self, status: int, inhalt) -> None:
        roh = json.dumps(inhalt).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def _erlaubt(self) -> bool:
        if RE_SCHLUESSEL.fullmatch(self.headers.get("Authorization", "")):
            return True
        self._antwort(401, {"ok": False, "error": "Schlüssel fehlt"})
        return False

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            return self._antwort(200, {"ok": True, "apns": True})
        if self.path == "/pushes":
            with SPERRE:
                return self._antwort(200, list(PUSHES))
        if self.path == "/v1/ich":
            return self._erlaubt() and self._antwort(200, {"ok": True, "name": "Testanlage"})
        self._antwort(404, {"ok": False})

    def do_POST(self):  # noqa: N802
        laenge = int(self.headers.get("Content-Length") or 0)
        try:
            inhalt = json.loads(self.rfile.read(laenge) or b"{}")
        except ValueError:
            return self._antwort(400, {"ok": False})
        if not self._erlaubt():
            return
        if self.path == "/v1/push":
            with SPERRE:
                PUSHES.append({"von": self.client_address[0], **inhalt})
            print(f"push: {inhalt.get('art')} von {self.client_address[0]}", flush=True)
            return self._antwort(200, {"ok": True, "delivered": True})
        if self.path in ("/v1/abmelden", "/v1/erreichbar"):
            return self._antwort(200, {"ok": True})
        self._antwort(404, {"ok": False})

    def do_DELETE(self):  # noqa: N802
        if self.path == "/pushes":
            with SPERRE:
                PUSHES.clear()
            return self._antwort(200, {"ok": True})
        self._antwort(404, {"ok": False})

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("0.0.0.0", 8093), Dienst).serve_forever()
