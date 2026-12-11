"""Test des FCM-Zweigs im push-relay (Nachrichtenform, Schlüssel fehlt). Start: python3 tests/test_fcm.py
Braucht die Pakete des Relays (httpx, aiohttp, PyJWT, cryptography) – im Container oder in einer venv."""
import os, sys, tempfile
os.environ.update(RELAY_DATA_DIR=tempfile.mkdtemp(), APNS_KEY_PATH="/nonexistent")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "push-relay"))
import relay

m = relay.fcm_body("tok:123", {"call-id": "c1", "video": 1, "cancel": "0"})["message"]
assert m["token"] == "tok:123"
assert m["data"] == {"call-id": "c1", "video": "1", "cancel": "0"}, m["data"]
assert m["android"]["priority"] == "high"
cfg = relay.Config()
assert not relay.FCMSender(cfg).configured, "ohne Schlüsseldatei nicht eingerichtet"
print("ALLE FCM-TESTS OK")
