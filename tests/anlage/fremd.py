"""Fremdes Gerät im Netz: reicht SIP-Pakete unter eigener Adresse an Asterisk weiter (Ablauf A11)"""
import os
import socket

ziel, rest = (os.environ["ZIEL"], 5080), None
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("0.0.0.0", 5099))
while True:
    data, adr = s.recvfrom(65535)
    if adr == ziel:
        if rest:
            s.sendto(data, rest)
    else:
        rest = adr
        s.sendto(data, ziel)
