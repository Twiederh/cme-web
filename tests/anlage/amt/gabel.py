#!/usr/bin/env python3
"""Gabel des simulierten Amts (Ablauf RP11): ein Anruf mit derselben Call-ID an jede Anmeldung von konto4 (Rand-Proxy und
Zentrale direkt), wie ein Anbieter, der an alle Bindungen eines Kontos gabelt. Nimmt eine Seite an: ACK, 3 s Ton 0x5B,
BYE. Ausgabe JSON: {"kontakte": [...], "antworten": {<ziel>: [Status, …]}, "gehoert": [Tonwerte], "fehler": …}
Läuft im Container amt (los.sh GABEL), das Konto steht als Argument (Standard konto4)."""
import json
import re
import secrets
import socket
import struct
import subprocess
import sys
import time

KONTO = sys.argv[1] if len(sys.argv) > 1 else "konto4"
TON = 0x5B


def kontakte() -> list[str]:
    aus = subprocess.run(["asterisk", "-rx", f"pjsip show aor {KONTO}"], capture_output=True, text=True).stdout
    # Die Tabelle (Contact: …) kürzt lange URIs ab (line=hua… statt des ganzen Kürzels): die Zeilen "contact : …" nennen
    # sie vollständig
    return re.findall(r"^\s*contact\s*:\s*(sips?:\S+)", aus, re.M)


def ziel(uri: str) -> tuple[str, int]:
    m = re.match(r"sips?:(?:[^@]*@)?([0-9.]+)(?::(\d+))?", uri)
    return m[1], int(m[2] or 5060)


def eigene(addr: tuple[str, int]) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(addr)
    ip = s.getsockname()[0]
    s.close()
    return ip


def main() -> int:
    ks = kontakte()
    out = {"kontakte": ks, "antworten": {}, "gehoert": [], "fehler": ""}
    if len(ks) < 2:
        out["fehler"] = f"{KONTO} hat {len(ks)} Anmeldungen"
        print(json.dumps(out))
        return 0
    sip = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sip.bind(("0.0.0.0", 0))
    port = sip.getsockname()[1]
    cid, ftag = secrets.token_hex(10) + "@amt.test", secrets.token_hex(5)
    zweige = {}
    for k in ks:
        addr = ziel(k)
        ip = eigene(addr)
        rtp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rtp.bind((ip, 0))
        rtp.settimeout(0.05)
        br = "z9hG4bK" + secrets.token_hex(8)
        sdp = (f"v=0\r\no=amt 1 1 IN IP4 {ip}\r\ns=-\r\nc=IN IP4 {ip}\r\nt=0 0\r\n"
               f"m=audio {rtp.getsockname()[1]} RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\na=sendrecv\r\n")
        kopf = [f"INVITE {k} SIP/2.0", f"Via: SIP/2.0/UDP {ip}:{port};branch={br};rport", "Max-Forwards: 70",
                f"From: <sip:+491701234567@amt.test>;tag={ftag}", f"To: <{k}>", f"Call-ID: {cid}", "CSeq: 1 INVITE",
                f"Contact: <sip:amt@{ip}:{port}>", "Content-Type: application/sdp", f"Content-Length: {len(sdp)}", "", ""]
        roh = ("\r\n".join(kopf) + sdp).encode()
        zweige[br] = {"k": k, "addr": addr, "ip": ip, "rtp": rtp, "roh": roh, "endgueltig": None}
        out["antworten"][k] = []
        sip.sendto(roh, addr)
    sip.settimeout(0.5)
    ende, gesendet = time.time() + 40, time.time()
    angenommen = None
    while time.time() < ende and any(z["endgueltig"] is None for z in zweige.values()):
        try:
            data, _ = sip.recvfrom(65535)
        except socket.timeout:
            if time.time() - gesendet > 1:          # Wiederholung, bis eine Antwort kommt (Timer A grob)
                for z in zweige.values():
                    if not out["antworten"][z["k"]]:
                        sip.sendto(z["roh"], z["addr"])
                gesendet = time.time()
            continue
        text = data.decode(errors="replace")
        m = re.match(r"SIP/2.0 (\d+)", text)
        bm = re.search(r"(?im)^via:[^\r\n]*branch=([^;\s,]+)", text)
        if not m or not bm or bm[1] not in zweige:
            continue
        z, code = zweige[bm[1]], int(m[1])
        out["antworten"][z["k"]].append(code)
        if code < 200 or z["endgueltig"] is not None:
            continue
        z["endgueltig"] = code
        to = re.search(r"(?im)^to:\s*(.*?)\r?$", text)[1]
        if code >= 300:                             # ACK im selben Zweig
            ack = [f"ACK {z['k']} SIP/2.0", f"Via: SIP/2.0/UDP {z['ip']}:{port};branch={bm[1]};rport", "Max-Forwards: 70",
                   f"From: <sip:+491701234567@amt.test>;tag={ftag}", f"To: {to}", f"Call-ID: {cid}", "CSeq: 1 ACK",
                   "Content-Length: 0", "", ""]
            sip.sendto("\r\n".join(ack).encode(), z["addr"])
            continue
        kontakt = re.search(r"(?im)^(?:contact|m):[^<\r\n]*<([^>]+)>", text)[1]
        routen = [r.strip() for z2 in re.findall(r"(?im)^record-route:\s*(.*?)\r?$", text) for r in z2.split(",")][::-1]
        body = text.partition("\r\n\r\n")[2]
        cip = re.search(r"c=IN IP4 ([0-9.]+)", body)[1]
        rport = int(re.search(r"m=audio (\d+)", body)[1])
        angenommen = (z, to, kontakt, routen, (cip, rport))
    if angenommen:
        z, to, kontakt, routen, medien = angenommen

        def anfrage(methode: str, cseq: int) -> bytes:
            h = [f"{methode} {kontakt} SIP/2.0", f"Via: SIP/2.0/UDP {z['ip']}:{port};branch=z9hG4bK{secrets.token_hex(8)};rport",
                 "Max-Forwards: 70", f"From: <sip:+491701234567@amt.test>;tag={ftag}", f"To: {to}", f"Call-ID: {cid}",
                 f"CSeq: {cseq} {methode}", *[f"Route: {r}" for r in routen], "Content-Length: 0", "", ""]
            return "\r\n".join(h).encode()
        sip.sendto(anfrage("ACK", 1), z["addr"])
        gehoert, t0, seq = set(), time.time(), 0
        while time.time() - t0 < 3:
            z["rtp"].sendto(struct.pack("!BBHII", 0x80, 8, seq, seq * 160, 0x1234) + bytes([TON]) * 160, medien)
            seq += 1
            try:
                p = z["rtp"].recv(2048)[12:]
                if len(p) >= 80 and len(set(p)) == 1 and p[0] not in (0xD5, 0x55, 0xFF, 0x7F):
                    gehoert.add(p[0])
            except socket.timeout:
                pass
        out["gehoert"] = sorted(gehoert)
        sip.sendto(anfrage("BYE", 2), z["addr"])
        try:
            sip.settimeout(3)
            out["bye"] = sip.recvfrom(65535)[0].decode(errors="replace").split("\r\n", 1)[0]
        except socket.timeout:
            out["bye"] = "keine Antwort"
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
