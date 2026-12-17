#!/usr/bin/env python3
"""
Prüfstand für ein Cisco-Enterprise-Telefon (78xx/88xx) ohne CME.

- HTTP 6970 und TFTP 69: liefert Dateien aus <dir>, protokolliert jede Anfrage (auch fehlende).
- SIP 5070 (UDP und TCP): nimmt alles an, beantwortet REGISTER mit 200 (ohne Digest),
  protokolliert jede Nachricht vollständig.
- Steuerung auf 127.0.0.1:6999: /restart, /reset (NOTIFY service-control), /status,
  /dialog/<zustand> (NOTIFY Event: dialog an das Abo des Telefons, Format wie die CME):
  klingelt, aktiv, gehalten, ende, leer; ?nr=<Nummer des Anrufers>&name=<Name>

Nur zum Beobachten, kein Gesprächsaufbau. Bericht: docs/superpowers/specs/2026-12-16-cisco-telefone-pruefung.md
Aufruf: python3 tools/cisco_pruef.py --ip <IP des Rechners> --dir <Ordner mit SEP<MAC>.cnf.xml> --log pruef.log
"""
from __future__ import annotations

import argparse
import http.server
import os
import re
import socket
import socketserver
import struct
import threading
import time
import urllib.parse
import uuid

LOG_LOCK = threading.Lock()
LOGF = None
REG: dict = {}          # letzte Anmeldung: callid, contact, transport, addr, conn
DLG: dict = {}          # Abo Event: dialog des Telefons und zuletzt gemeldeter Zustand


def log(kind: str, text: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} [{kind}] {text}"
    with LOG_LOCK:
        print(line, flush=True)
        if LOGF:
            LOGF.write(line + "\n")
            LOGF.flush()


# ---------------- HTTP 6970 ----------------

def make_http(root: str):
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=root, **kw)

        protocol_version = "HTTP/1.1"
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                          ".xml": "text/xml", ".tlv": "application/octet-stream"}

        def log_message(self, fmt, *args):
            pass

        def log_request(self, code="-", size="-"):
            log("HTTP", f"{self.client_address[0]} {self.command} {self.path} -> {code}")

        def send_head(self):
            p = os.path.join(root, self.path.lstrip("/").split("?")[0])
            da = os.path.isfile(p)
            h = "; ".join(f"{k}: {v}" for k, v in self.headers.items())
            log("HTTP", f"{self.client_address[0]} {self.request_version} GET {self.path} "
                        f"({'da' if da else 'FEHLT'}) [{h}]")
            if da and "If-Modified-Since" in self.headers:
                del self.headers["If-Modified-Since"]     # immer ganze Datei
            return super().send_head()
    return H


# ---------------- TFTP 69 ----------------

def tftp_serve(root: str, port: int) -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))
    while True:
        data, addr = s.recvfrom(2048)
        if len(data) < 4 or struct.unpack("!H", data[:2])[0] != 1:
            continue
        parts = data[2:].split(b"\0")
        name = parts[0].decode(errors="replace")
        opts = {}
        for i in range(2, len(parts) - 1, 2):
            if parts[i]:
                opts[parts[i].decode().lower()] = parts[i + 1].decode()
        threading.Thread(target=tftp_send, args=(root, name, opts, addr), daemon=True).start()


def tftp_send(root: str, name: str, opts: dict, addr) -> None:
    p = os.path.abspath(os.path.join(root, name.lstrip("/")))
    t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    t.bind(("0.0.0.0", 0))
    t.settimeout(2)
    if not p.startswith(os.path.abspath(root)) or not os.path.isfile(p):
        log("TFTP", f"{addr[0]} RRQ {name} -> FEHLT {opts or ''}")
        t.sendto(struct.pack("!HH", 5, 1) + b"File not found\0", addr)
        return
    data = open(p, "rb").read()
    log("TFTP", f"{addr[0]} RRQ {name} -> ok ({len(data)} B) {opts or ''}")
    blk = 512
    oack = {}
    if "blksize" in opts:
        blk = max(8, min(int(opts["blksize"]), 1428))
        oack["blksize"] = str(blk)
    if "tsize" in opts:
        oack["tsize"] = str(len(data))
    if oack:
        pkt = struct.pack("!H", 6) + b"".join(k.encode() + b"\0" + v.encode() + b"\0" for k, v in oack.items())
        if not _send_wait(t, pkt, addr, 0):
            return
    n = 1
    off = 0
    while True:
        chunk = data[off:off + blk]
        if not _send_wait(t, struct.pack("!HH", 3, n & 0xFFFF) + chunk, addr, n & 0xFFFF):
            log("TFTP", f"{addr[0]} {name}: Abbruch bei Block {n}")
            return
        off += blk
        n += 1
        if len(chunk) < blk:
            return


def _send_wait(t, pkt, addr, ack) -> bool:
    for _ in range(5):
        t.sendto(pkt, addr)
        try:
            while True:
                d, a = t.recvfrom(1024)
                if len(d) >= 4 and struct.unpack("!HH", d[:4]) == (4, ack):
                    return True
        except socket.timeout:
            continue
    return False


# ---------------- SIP ----------------

def hdr(msg: str, name: str) -> str:
    m = re.search(rf"^(?:{name}):\s*(.*)$", msg, re.M | re.I)
    return m.group(1).strip() if m else ""


def hdrs(msg: str, name: str) -> list[str]:
    return [m.strip() for m in re.findall(rf"^(?:{name}):\s*(.*)$", msg, re.M | re.I)]


OPTIONSIND = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<x-cisco-remotecc-response>\n<response>\n<code>200</code>\n'
    '<optionsind>\n<combine max="6">\n<remotecc><status /></remotecc>\n<service-control />\n</combine>\n'
    '<dialog usage="hook status"><unot /></dialog>\n<dialog usage="shared line"><unot /></dialog>\n'
    '<presence usage="blf speed dial"><unot /></presence>\n<joinreq></joinreq>\n</optionsind>\n'
    '</response>\n</x-cisco-remotecc-response>\n')


class Sip:
    def __init__(self, ip: str, port: int, optionsind: bool):
        self.ip, self.port, self.optionsind = ip, port, optionsind
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.udp.bind(("0.0.0.0", port))
        self.cseq = 100

    def run(self) -> None:
        threading.Thread(target=self.udp_loop, daemon=True).start()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.port))
        srv.listen(8)
        threading.Thread(target=self.tcp_accept, args=(srv,), daemon=True).start()

    def udp_loop(self) -> None:
        while True:
            d, a = self.udp.recvfrom(65535)
            if d.strip() == b"":
                continue
            self.handle(d.decode(errors="replace"), a, "udp", None)

    def tcp_accept(self, srv) -> None:
        while True:
            c, a = srv.accept()
            log("SIP", f"TCP-Verbindung von {a[0]}:{a[1]}")
            threading.Thread(target=self.tcp_loop, args=(c, a), daemon=True).start()

    def tcp_loop(self, c, a) -> None:
        buf = b""
        while True:
            try:
                d = c.recv(65535)
            except OSError:
                d = b""
            if not d:
                log("SIP", f"TCP-Verbindung {a[0]}:{a[1]} zu")
                return
            buf += d
            while True:
                buf = buf.lstrip(b"\r\n")
                i = buf.find(b"\r\n\r\n")
                if i < 0:
                    break
                head = buf[:i].decode(errors="replace")
                m = re.search(r"^(?:Content-Length|l):\s*(\d+)", head, re.M | re.I)
                ln = int(m.group(1)) if m else 0
                if len(buf) < i + 4 + ln:
                    break
                msg = buf[:i + 4 + ln].decode(errors="replace")
                buf = buf[i + 4 + ln:]
                self.handle(msg, a, "tcp", c)

    def send(self, text: str, addr, transport: str, conn) -> None:
        log("SIP>", f"an {addr[0]}:{addr[1]} ({transport})\n{text}")
        b = text.encode()
        if transport == "tcp" and conn is not None:
            conn.sendall(b)
        else:
            self.udp.sendto(b, addr)

    def reply(self, req: str, code: str, addr, transport, conn, extra: str = "", body: str = "",
              ctype: str = "", totag: str = "") -> None:
        to = hdr(req, "To|t")
        if ";tag=" not in to:
            to += f";tag={totag or uuid.uuid4().hex[:10]}"
        lines = [f"SIP/2.0 {code}"]
        lines += [f"Via: {v}" for v in hdrs(req, "Via|v")]
        lines += [f"From: {hdr(req, 'From|f')}", f"To: {to}", f"Call-ID: {hdr(req, 'Call-ID|i')}",
                  f"CSeq: {hdr(req, 'CSeq')}", "Server: cisco-pruef"]
        if extra:
            lines.append(extra.rstrip("\r\n"))
        if body:
            lines.append(f"Content-Type: {ctype}")
        lines.append(f"Content-Length: {len(body.encode())}")
        self.send("\r\n".join(lines) + "\r\n\r\n" + body, addr, transport, conn)

    def handle(self, msg: str, addr, transport: str, conn) -> None:
        log("SIP<", f"von {addr[0]}:{addr[1]} ({transport})\n{msg}")
        first = msg.split("\r\n", 1)[0]
        if first.startswith("SIP/2.0"):
            return
        method = first.split(" ", 1)[0]
        if method == "ACK":
            return
        if method == "REGISTER":
            contact = hdr(msg, "Contact|m")
            exp = hdr(msg, "Expires") or "3600"
            REG.update(callid=hdr(msg, "Call-ID|i"), contact=contact, transport=transport,
                       addr=addr, conn=conn, to=hdr(msg, "To|t"))
            extra = f"Contact: {contact};expires={exp}\r\nExpires: {exp}\r\nDate: " + \
                time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())
            body = ""
            ct = hdr(msg, "Content-Type|c")
            if self.optionsind and "remotecc" in ct:
                self.reply(msg, "200 OK", addr, transport, conn, extra, OPTIONSIND,
                           "application/x-cisco-remotecc-response+xml")
                return
            self.reply(msg, "200 OK", addr, transport, conn, extra, body)
        elif method == "SUBSCRIBE":
            ev = hdr(msg, "Event|o").split(";")[0].strip().lower()
            exp = hdr(msg, "Expires") or "3600"
            if ev == "dialog":
                cid = hdr(msg, "Call-ID|i")
                if DLG.get("callid") != cid:
                    DLG.clear()
                    DLG.update(callid=cid, totag=uuid.uuid4().hex[:10], version=0)
                m = re.search(r"<([^>]+)>", hdr(msg, "Contact|m"))
                DLG.update(addr=addr, transport=transport, conn=conn, from_=hdr(msg, "From|f"),
                           to=re.sub(r";tag=[^;>]*", "", hdr(msg, "To|t")), contact=m.group(1) if m else "",
                           expires=exp)
                self.reply(msg, "202 Accepted", addr, transport, conn,
                           f"Expires: {exp}\r\nContact: <sip:pruef@{self.ip}:{self.port};transport={transport}>",
                           totag=DLG["totag"])
                self.notify_dialog(DLG.get("zustand", "leer"), DLG.get("nr", ""), DLG.get("name", ""),
                                   ende=exp == "0")
                return
            self.reply(msg, "202 Accepted", addr, transport, conn,
                       f"Expires: {exp}\r\nContact: <sip:pruef@{self.ip}:{self.port}>")
        elif method == "PUBLISH":
            self.reply(msg, "200 OK", addr, transport, conn,
                       f"SIP-ETag: {uuid.uuid4().hex[:8]}\r\nExpires: {hdr(msg, 'Expires') or '3600'}")
        elif method == "REFER":
            self.reply(msg, "202 Accepted", addr, transport, conn)
        elif method == "INVITE":
            self.reply(msg, "480 Temporarily Unavailable", addr, transport, conn)
        else:
            self.reply(msg, "200 OK", addr, transport, conn)

    def notify_service(self, action: str) -> str:
        if not REG:
            return "keine Anmeldung"
        self.cseq += 1
        m = re.search(r"<sip:([^>]+)>", REG["contact"]) or re.search(r"sip:([^;>\s]+)", REG["contact"])
        ruri = "sip:" + m.group(1) if m else REG["contact"]
        addr, tr, conn = REG["addr"], REG["transport"], REG["conn"]
        body = (f"action={action}\r\nRegisterCallId={{{REG['callid']}}}\r\n"
                "ConfigVersionStamp={00000000-0000-0000-0000-000000000000}\r\n"
                "DialplanVersionStamp={00000000-0000-0000-0000-000000000000}\r\n"
                "SoftkeyVersionStamp={00000000-0000-0000-0000-000000000000}\r\n"
                "FeatureControlVersionStamp={00000000-0000-0000-0000-000000000000}\r\n"
                "HeadsetVersionStamp={0-0000000000}\r\n")
        to = re.sub(r";tag=[^;>]*", "", REG["to"])
        txt = (f"NOTIFY {ruri} SIP/2.0\r\n"
               f"Via: SIP/2.0/{tr.upper()} {self.ip}:{self.port};branch=z9hG4bK{uuid.uuid4().hex[:12]};rport\r\n"
               f"From: <sip:pruef@{self.ip}>;tag={uuid.uuid4().hex[:8]}\r\n"
               f"To: {to}\r\nCall-ID: {uuid.uuid4().hex}@{self.ip}\r\nCSeq: {self.cseq} NOTIFY\r\n"
               f"Max-Forwards: 70\r\nEvent: service-control\r\nSubscription-State: active\r\n"
               f"Contact: <sip:pruef@{self.ip}:{self.port}>\r\nContent-Type: text/plain\r\n"
               f"Content-Length: {len(body)}\r\n\r\n{body}")
        self.send(txt, addr, tr, conn)
        return f"NOTIFY {action} gesendet"


    def notify_dialog(self, zustand: str, nr: str = "", name: str = "", ende: bool = False) -> str:
        """NOTIFY im Abo Event: dialog, Inhalt wie die CME ihn schickt (pval, nicht pvalue)"""
        if not DLG.get("callid"):
            return "kein dialog-Abo"
        DLG.update(zustand=zustand, nr=nr or DLG.get("nr") or "01790000000", name=name or DLG.get("name") or "Pruef")
        DLG["version"] += 1
        ent = re.search(r"sip:([^>;]+)", DLG["to"]).group(1)
        nummer = ent.split("@")[0]
        d = ""
        if zustand in ("klingelt", "aktiv", "gehalten", "ende"):
            st = {"klingelt": "early", "aktiv": "confirmed", "gehalten": "confirmed", "ende": "terminated"}[zustand]
            rend = '<param pname="+sip.rendering" pval="no"/>' if zustand == "gehalten" else ""
            # wie die CME: Cisco-Erweiterung call:instance/orientation/lock, sonst zeigt das 8845 nichts an
            d = (f'<dialog id="77" call-id="pruef77@{self.ip}" local-tag="lt77" remote-tag="rt77" '
                 f'direction="recipient"><state>{st}</state><call:instance>1</call:instance>'
                 f'<call:orientation>From</call:orientation><call:lock>unlocked</call:lock>'
                 f'<local><identity display="{nummer}">sip:{nummer}@{self.ip}:5060</identity>'
                 f'<target uri="sip:{nummer}@{self.ip}:5060">{rend}</target></local>'
                 f'<remote><identity display="{DLG["name"]}">sip:{DLG["nr"]}@{self.ip}</identity></remote></dialog>')
        body = ('<?xml version="1.0" encoding="UTF-8"?><dialog-info xmlns="urn:ietf:params:xml:ns:dialog-info" '
                'xmlns:call="urn:x-cisco:parmams:xml:ns:dialog-info:dialog:callinfo-dialog" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                'xsi:schemaLocation="urn:ietf:params:xml:ns:dialog-info" '
                f'version="{DLG["version"]}" notify-state="{"partial" if d else "full"}" '
                f'entity="sip:{nummer}@{self.ip}">{d}</dialog-info>')
        self.cseq += 1
        sub = "terminated;reason=timeout" if ende else f"active;expires={DLG.get('expires', '3600')}"
        txt = (f"NOTIFY {DLG['contact']} SIP/2.0\r\n"
               f"Via: SIP/2.0/{DLG['transport'].upper()} {self.ip}:{self.port};"
               f"branch=z9hG4bK{uuid.uuid4().hex[:12]};rport\r\n"
               f"From: {DLG['to']};tag={DLG['totag']}\r\nTo: {DLG['from_']}\r\n"
               f"Call-ID: {DLG['callid']}\r\nCSeq: {self.cseq} NOTIFY\r\nMax-Forwards: 70\r\n"
               f"Event: dialog\r\nSubscription-State: {sub}\r\n"
               f"Contact: <sip:pruef@{self.ip}:{self.port};transport={DLG['transport']}>\r\n"
               f"Content-Type: application/dialog-info+xml\r\nContent-Length: {len(body.encode())}\r\n\r\n{body}")
        self.send(txt, DLG["addr"], DLG["transport"], DLG["conn"])
        return f"NOTIFY dialog {zustand} gesendet (Version {DLG['version']})"


def control(sip: Sip, port: int) -> None:
    class C(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            p, q = u.path.strip("/"), dict(urllib.parse.parse_qsl(u.query))
            if p in ("restart", "reset"):
                out = sip.notify_service(p)
            elif p.startswith("dialog/"):
                out = sip.notify_dialog(p.split("/", 1)[1], q.get("nr", ""), q.get("name", ""))
            else:
                out = repr({k: v for k, v in REG.items() if k != "conn"})
            self.send_response(200)
            self.end_headers()
            self.wfile.write((out + "\n").encode())
    socketserver.TCPServer.allow_reuse_address = True
    http.server.ThreadingHTTPServer(("127.0.0.1", port), C).serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", required=True)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--sip-port", type=int, default=5070)
    ap.add_argument("--http-port", type=int, default=6970)
    ap.add_argument("--tftp-port", type=int, default=69)
    ap.add_argument("--ctl-port", type=int, default=6999)
    ap.add_argument("--log", required=True)
    ap.add_argument("--ohne-optionsind", action="store_true")
    a = ap.parse_args()
    global LOGF
    LOGF = open(a.log, "a")
    sip = Sip(a.ip, a.sip_port, not a.ohne_optionsind)
    sip.run()
    threading.Thread(target=tftp_serve, args=(a.dir, a.tftp_port), daemon=True).start()
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    threading.Thread(target=http.server.ThreadingHTTPServer(("0.0.0.0", a.http_port),
                                                            make_http(a.dir)).serve_forever, daemon=True).start()
    log("START", f"HTTP {a.http_port}, TFTP {a.tftp_port}, SIP {a.sip_port}, Steuerung 127.0.0.1:{a.ctl_port}")
    control(sip, a.ctl_port)


if __name__ == "__main__":
    main()
