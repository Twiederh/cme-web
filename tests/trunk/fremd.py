"""Fremde Adresse im Internet (Ablauf TK5): schickt auf Anfrage ein INVITE an Kamailio und meldet die erste
endgültige Antwort. GET /?port=<n> -> Statuszeile oder "keine Antwort" (nach 4 s)."""
import http.server
import os
import re
import secrets
import socket
import urllib.parse

ZIEL = os.environ["HOST_IP"]


def invite(port: int) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", 0))
    s.settimeout(4)
    ich = s.getsockname()[1]
    ip = socket.gethostbyname(socket.gethostname())
    msg = (f"INVITE sip:+4930555100@{ZIEL}:{port} SIP/2.0\r\n"
           f"Via: SIP/2.0/UDP {ip}:{ich};branch=z9hG4bK{secrets.token_hex(6)};rport\r\nMax-Forwards: 70\r\n"
           f"From: <sip:+491701234567@{ip}>;tag={secrets.token_hex(4)}\r\nTo: <sip:+4930555100@{ZIEL}>\r\n"
           f"Call-ID: {secrets.token_hex(8)}\r\nCSeq: 1 INVITE\r\nContact: <sip:+491701234567@{ip}:{ich}>\r\n"
           "Content-Length: 0\r\n\r\n")
    s.sendto(msg.encode(), (ZIEL, port))
    try:
        while True:
            daten = s.recv(65536).decode(errors="replace")
            m = re.match(r"(SIP/2.0 [2-6]\d\d[^\r\n]*)", daten)
            if m:
                return m.group(1)
    except socket.timeout:
        return "keine Antwort"
    finally:
        s.close()


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        text = invite(int(q["port"][0])).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", 8099), H).serve_forever()
