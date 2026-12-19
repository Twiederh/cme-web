"""Telefondienste: Absenderprüfung, Gateway des Containers, Zuordnung Adresse -> Gerät (telefondienst.py)"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import telefondienst as t

with tempfile.NamedTemporaryFile("w", suffix=".route") as f:
    f.write("Iface\tDestination\tGateway\tFlags\neth0\t00000000\t80001EAC\t0003\neth0\t00001EAC\t00000000\t0001\n")
    f.flush()
    assert t.gateways(f.name) == {"172.30.0.128"}
assert t.gateways("/gibt/es/nicht") == set()


def app(environ, start):
    start("200 OK", [])
    return [environ["REMOTE_ADDR"].encode()]


def ruf(**e):
    aus = []
    body = t.NurTelefone(app, {"172.30.0.128"})(e, lambda s, h: aus.append(s))
    return aus[0][:3], b"".join(body)


gut = {"PATH_INFO": "/ipphone/dir", "REMOTE_ADDR": "172.30.0.128", "HTTP_X_CME_TELEFON": "192.0.2.7"}
assert ruf(**gut) == ("200", b"192.0.2.7")
assert ruf(**{**gut, "REMOTE_ADDR": "172.30.0.14"})[0] == "403"
assert ruf(**{**gut, "HTTP_X_CME_TELEFON": "x"})[0] == "403"
assert ruf(**{**gut, "PATH_INFO": "/api/anlage"})[0] == "404"
assert t.geraet_zu("192.0.2.7", {"A": "st2/192.0.2.7:5060", "B": "192.0.2.7:5060"}, {"A", "B"}) == "B"
print("ok")
