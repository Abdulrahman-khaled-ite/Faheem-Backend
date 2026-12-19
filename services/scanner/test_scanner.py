import hashlib
import http.client
import json
import os
import socket
import struct
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch

from services.scanner.server import Handler, ping_clamav, scan_pdf, scan_stream


def _read_instream_payload(conn):
    header = conn.recv(10)
    assert header == b"zINSTREAM\0", f"unexpected command: {header!r}"
    out = bytearray()
    while True:
        raw_len = bytearray()
        while len(raw_len) < 4:
            chunk = conn.recv(4 - len(raw_len))
            if not chunk:
                raise EOFError("truncated chunk header")
            raw_len.extend(chunk)
        size, = struct.unpack("!I", raw_len)
        if size == 0:
            break
        remaining = size
        while remaining:
            piece = conn.recv(remaining)
            if not piece:
                raise EOFError("truncated chunk payload")
            out.extend(piece)
            remaining -= len(piece)
    return bytes(out)


class _MockClamd:
    def __init__(self, mode="ok"):
        self.mode = mode
        self.received = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = self._sock.getsockname()[1]
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        self._sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(3)
                peek = conn.recv(5, socket.MSG_PEEK)
                if peek.startswith(b"zPING"):
                    conn.recv(6)
                    conn.sendall(b"PONG\0" if self.mode != "bad_ping" else b"ERR\0")
                    continue
                self.received = _read_instream_payload(conn)
                if self.mode == "ok":
                    conn.sendall(b"stream: OK\0")
                elif self.mode == "infected":
                    conn.sendall(b"stream: Eicar-Signature FOUND\0")
                elif self.mode == "error":
                    conn.sendall(b"ERROR\0")
                # 'drop' closes connection without replying

    def close(self):
        self._stop = True
        self._sock.close()
        self._thread.join(timeout=2)


class ScannerServiceTests(unittest.TestCase):
    def test_clamav_ping_and_instream_clean_and_infected(self):
        clean_srv = _MockClamd("ok")
        self.addCleanup(clean_srv.close)
        payload = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
        self.assertTrue(ping_clamav(host="127.0.0.1", port=clean_srv.port))
        out = scan_pdf(payload, host="127.0.0.1", port=clean_srv.port)
        self.assertEqual(out, {"clean": True, "digest": hashlib.sha256(payload).hexdigest(), "engine": "clamav"})
        self.assertEqual(clean_srv.received, payload)

        dirty_srv = _MockClamd("infected")
        self.addCleanup(dirty_srv.close)
        dirty_out = scan_pdf(payload, host="127.0.0.1", port=dirty_srv.port)
        self.assertEqual(dirty_out["clean"], False)
        self.assertEqual(dirty_out["signature"], "Eicar-Signature")
        self.assertEqual(dirty_out["digest"], hashlib.sha256(payload).hexdigest())

    def test_http_endpoint_auth_validation_and_fail_closed(self):
        clamd = _MockClamd("ok")
        self.addCleanup(clamd.close)
        httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]

        env = {"FAHEEM_SCANNER_TOKEN": "scanner-secret-token", "FAHEEM_CLAMAV_HOST": "127.0.0.1",
               "FAHEEM_CLAMAV_PORT": str(clamd.port)}
        with patch.dict(os.environ, env, clear=False):
            # Health check succeeds when clamd answers PONG
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/health")
            r = conn.getresponse()
            self.assertEqual(200, r.status)
            self.assertEqual({"status": "ok", "engine": "clamav"}, json.loads(r.read()))
            conn.close()

            # Missing/wrong bearer rejected with 403
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/v1/scan", body=b"%PDF-1.4\n",
                         headers={"Authorization": "Bearer wrong", "Content-Type": "application/pdf"})
            self.assertEqual(403, conn.getresponse().status)
            conn.close()

            # Non-PDF Content-Type rejected with 415
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/v1/scan", body=b"plain",
                         headers={"Authorization": "Bearer scanner-secret-token", "Content-Type": "text/plain"})
            self.assertEqual(415, conn.getresponse().status)
            conn.close()

            # Valid clean scan
            pdf = b"%PDF-1.4\nsynthetic clean bytes\n%%EOF"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/v1/scan", body=pdf,
                         headers={"Authorization": "Bearer scanner-secret-token", "Content-Type": "application/pdf"})
            r = conn.getresponse()
            self.assertEqual(200, r.status)
            self.assertEqual({"clean": True, "digest": hashlib.sha256(pdf).hexdigest(), "engine": "clamav"},
                             json.loads(r.read()))
            conn.close()

            # Infected scan returns clean=False
            clamd.mode = "infected"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/v1/scan", body=pdf,
                         headers={"Authorization": "Bearer scanner-secret-token", "Content-Type": "application/pdf"})
            r = conn.getresponse()
            self.assertEqual(200, r.status)
            self.assertFalse(json.loads(r.read())["clean"])
            conn.close()

            # Clamd protocol error fails closed with 503
            clamd.mode = "error"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/v1/scan", body=pdf,
                         headers={"Authorization": "Bearer scanner-secret-token", "Content-Type": "application/pdf"})
            self.assertEqual(503, conn.getresponse().status)
            conn.close()
