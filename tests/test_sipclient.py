"""Tests für tests/anlage/sipclient.py ohne Netz. Start: tests/run.sh test_sipclient"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "anlage"))
from sipclient import Dialog, build_sdp, digest_response, parse_message, parse_sdp, replaces  # noqa: E402


class SipTest(unittest.TestCase):
    def test_digest_rfc2617(self):
        self.assertEqual(digest_response("Mufasa", "testrealm@host.com", "Circle Of Life", "GET", "/dir/index.html",
                                         "dcd98b7102dd2f0e8b11d0f600bfb0c093", "auth", "00000001", "0a4f113b"),
                         "6629fae49393a05397450978507c4ef1")

    def test_parse_antwort(self):
        m = parse_message(b"SIP/2.0 180 Ringing\r\nTo: <sip:21@lab.test>;tag=abc\r\nv: x\r\n\r\n")
        self.assertEqual(m.status, 180)
        self.assertTrue(m.header("to").endswith("tag=abc"))
        self.assertEqual(m.header("Via"), "x")          # Kurzform

    def test_parse_anfrage(self):
        m = parse_message(b"BYE sip:21@1.2.3.4 SIP/2.0\r\nRecord-Route: <sip:a>\r\nRecord-Route: <sip:b>\r\n\r\nkoerper")
        self.assertIsNone(m.status)
        self.assertEqual((m.method, m.uri, m.body), ("BYE", "sip:21@1.2.3.4", "koerper"))
        self.assertEqual(m.all("record-route"), ["<sip:a>", "<sip:b>"])

    def test_hold_sdp_ist_sendonly(self):
        self.assertIn("a=sendonly", build_sdp("192.0.2.1", 20000, hold=True))
        self.assertIn("a=sendrecv", build_sdp("192.0.2.1", 20000, hold=False))

    def test_parse_sdp(self):
        self.assertEqual(parse_sdp(build_sdp("192.0.2.1", 20000, hold=True)), ("192.0.2.1", 20000, "sendonly"))

    def test_replaces_reihenfolge(self):
        d = Dialog.__new__(Dialog)
        d.call_id, d.local_tag, d.remote_tag = "c1", "geraet", "asterisk"
        self.assertEqual(replaces(d, "rfc"), "c1;to-tag=asterisk;from-tag=geraet")
        self.assertEqual(replaces(d, "cme"), "c1;to-tag=geraet;from-tag=asterisk")


class ToneTest(unittest.TestCase):
    def test_hoerbarer_ton(self):
        from sipclient import alaw, hoerbar
        # Werte aus der A-law-Tabelle (G.711): Stille, Vollausschlag
        self.assertEqual((alaw(0), alaw(32767), alaw(-32768)), (0xD5, 0xAA, 0x2A))
        a = hoerbar(400)
        self.assertEqual(len(a), 160)                        # 400 Hz: 8 ganze Perioden je Paket, keine Sprünge
        self.assertEqual(hoerbar(800)[:10], hoerbar(800)[10:20])
        self.assertEqual(a[:20], a[20:40])
        self.assertGreater(len(set(a)), 5)


if __name__ == "__main__":
    unittest.main()
