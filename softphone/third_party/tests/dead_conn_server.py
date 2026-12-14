"""Registrar für test_dead_conn: nimmt REGISTER an, meldet INVITE als klingelnd. Schließt eine Verbindung nie.
Mit „reset“ als drittem Wert antwortet Verbindung 1 auf ein INVITE mit RST (Server neu gestartet, Gerät schlief)."""
import re, socket, struct, sys, threading
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind((sys.argv[1], int(sys.argv[2]))); s.listen()
offen = []


def bedienen(c, nr):
    puffer = b""
    while daten := c.recv(65536):
        puffer += daten
        while b"\r\n\r\n" in puffer:
            kopf, rest = puffer.split(b"\r\n\r\n", 1)
            if not kopf.strip():
                puffer = rest; continue
            n = int((re.search(rb"(?im)^(?:Content-Length|l):\s*(\d+)", kopf) or [0, 0])[1])
            if len(rest) < n:
                break
            puffer, zeilen = rest[n:], kopf.decode().strip().split("\r\n")
            art = zeilen[0].split()[0]
            print(f"Verbindung {nr}: {art}", flush=True)
            if art == "INVITE" and nr == 1 and "reset" in sys.argv:
                c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)); c.close(); return
            if art not in ("REGISTER", "INVITE"):
                continue
            h = [z for z in zeilen if re.match(r"(?i)(via|from|call-id|cseq|contact):", z)]
            h += [z + ";tag=x" for z in zeilen if re.match(r"(?i)to:", z)]
            c.sendall("\r\n".join(["SIP/2.0 " + ("200 OK" if art == "REGISTER" else "180 Ringing"), *h,
                                   "Expires: 600", "Content-Length: 0", "", ""]).encode())


while True:
    c, _ = s.accept(); offen.append(c)
    threading.Thread(target=bedienen, args=(c, len(offen)), daemon=True).start()
