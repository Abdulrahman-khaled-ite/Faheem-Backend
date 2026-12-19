import http.client
import json
import os
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch

from services.phone_verifier.server import ChallengeStore, Handler, normalize_syrian_phone


class PhoneVerifierTests(unittest.TestCase):
    def test_syrian_phone_normalization_and_reverse_sms_single_use(self):
        self.assertEqual("0912345678", normalize_syrian_phone("+963 912-345-678"))
        self.assertEqual("0912345678", normalize_syrian_phone("00963912345678"))
        self.assertEqual("0912345678", normalize_syrian_phone("٠٩١٢٣٤٥٦٧٨"))
        with self.assertRaises(ValueError):
            normalize_syrian_phone("+15551234567")

        store = ChallengeStore(ttl_seconds=60, max_attempts=3)
        chal = "a" * 64
        code = store.create("0912345678", chal, mode="reverse_sms", now=100.0)

        # Before inbound SMS arrives, presenting even the raw code fails closed.
        self.assertFalse(store.verify("0912345678", chal, code, now=101.0)["verified"])

        # Inbound SMS from another phone fails; inbound SMS from the same normalized SIM unlocks it.
        self.assertFalse(store.record_inbound_sms("+963987654321", f"FH-{code}", "msg-other", now=102.0)["matched"])
        self.assertTrue(store.record_inbound_sms("+963912345678", f"FH-{code}", "msg-1", now=103.0)["matched"])

        ok = store.verify("0912345678", chal, f"fh-{code}", now=104.0)
        self.assertTrue(ok["verified"])
        self.assertTrue(ok["evidence_ref"].startswith("u04:reverse_sms:"))

        # Single-use replay rejected.
        self.assertFalse(store.verify("0912345678", chal, code, now=105.0)["verified"])

    def test_attempt_limit_and_expiry(self):
        store = ChallengeStore(ttl_seconds=30, max_attempts=2)
        chal = "b" * 64
        code = store.create("0912345601", chal, mode="android_sms_gateway", now=200.0)
        self.assertFalse(store.verify("0912345601", chal, "000000", now=201.0)["verified"])
        self.assertFalse(store.verify("0912345601", chal, "111111", now=202.0)["verified"])
        # Exceeded 2 attempts: even the genuine code is now permanently rejected.
        self.assertFalse(store.verify("0912345601", chal, code, now=203.0)["verified"])

        chal2 = "c" * 64
        code2 = store.create("0912345602", chal2, mode="android_sms_gateway", now=200.0)
        self.assertFalse(store.verify("0912345602", chal2, code2, now=250.0)["verified"])

    def test_http_endpoints_auth_reverse_sms_and_fail_closed_gateway(self):
        httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]

        env = {
            "FAHEEM_PHONE_VERIFIER_TOKEN": "core-secret",
            "FAHEEM_INBOUND_SMS_TOKEN": "sim-gateway-secret",
            "FAHEEM_PHONE_VERIFIER_MODE": "reverse_sms",
        }
        with patch.dict(os.environ, env, clear=False):
            # Health check succeeds
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/health")
            r = c.getresponse()
            self.assertEqual(200, r.status)
            self.assertEqual({"status": "ok", "mode": "reverse_sms"}, json.loads(r.read()))
            c.close()

            # Unauthorized challenge blocked with 403
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("POST", "/v1/challenges", body=json.dumps({"phone": "0912345670", "challenge": "d" * 64}),
                      headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"})
            self.assertEqual(403, c.getresponse().status)
            c.close()

            # Android gateway mode fails closed (503) when unconfigured
            with patch.dict(os.environ, {"FAHEEM_PHONE_VERIFIER_MODE": "android_sms_gateway"}, clear=False):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("POST", "/v1/challenges", body=json.dumps({"phone": "0912345670", "challenge": "e" * 64}),
                          headers={"Authorization": "Bearer core-secret", "Content-Type": "application/json"})
                self.assertEqual(503, c.getresponse().status)
                c.close()
