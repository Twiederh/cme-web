# rtpengine-Attrappe (NG über UDP, bencode): antwortet ok und gibt das SDP zurück, protokolliert Befehl und Call-ID
import socket, sys
def dec(b, i=0):
    c = b[i:i+1]
    if c == b"d":
        i += 1; d = {}
        while b[i:i+1] != b"e":
            k, i = dec(b, i); v, i = dec(b, i); d[k] = v
        return d, i + 1
    if c == b"l":
        i += 1; l = []
        while b[i:i+1] != b"e":
            v, i = dec(b, i); l.append(v)
        return l, i + 1
    if c == b"i":
        j = b.index(b"e", i); return int(b[i+1:j]), j + 1
    j = b.index(b":", i); n = int(b[i:j]); return b[j+1:j+1+n], j + 1 + n
def enc(o):
    if isinstance(o, dict): return b"d" + b"".join(enc(k) + enc(v) for k, v in sorted(o.items())) + b"e"
    if isinstance(o, bytes): return str(len(o)).encode() + b":" + o
    if isinstance(o, str): return enc(o.encode())
    if isinstance(o, int): return b"i%de" % o
    if isinstance(o, list): return b"l" + b"".join(enc(x) for x in o) + b"e"
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 2223))
while True:
    d, a = s.recvfrom(65535)
    cookie, rest = d.split(b" ", 1)
    m, _ = dec(rest)
    cmd = m.get(b"command", b"").decode()
    r = {"result": "pong"} if cmd == "ping" else {"result": "ok"}
    if b"sdp" in m: r["sdp"] = m[b"sdp"]
    if cmd != "ping":
        print(cmd, m.get(b"call-id", b"").decode(), m.get(b"transport-protocol", b"").decode(), flush=True)
    s.sendto(cookie + b" " + enc(r), a)
