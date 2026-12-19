"""Private ClamAV-backed malware scanning HTTP adapter for Faheem contributions."""

import hashlib
import hmac
import json
import os
import re
import socket
import struct
from http.server import BaseHTTPRequestHandler, HTTPServer


MAX_SCAN_BYTES = 25 * 1024 * 1024
_CHUNK_BYTES = 65_536
_FOUND_RE = re.compile(r"^stream:\s*(.+?)\s+FOUND$")


def _clamav_target():
    host = os.environ.get("FAHEEM_CLAMAV_HOST", "clamav").strip() or "clamav"
    port = int(os.environ.get("FAHEEM_CLAMAV_PORT", "3310"))
    return host, port


def ping_clamav(*, host=None, port=None, timeout=5):
    """Return True only when clamd responds with PONG."""
    target = (host or _clamav_target()[0], port or _clamav_target()[1])
    with socket.create_connection(target, timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(b"zPING\0")
        reply = sock.recv(64)
    return reply.rstrip(b"\x00\r\n") == b"PONG"


def scan_stream(payload, *, host=None, port=None, timeout=20):
    """Stream bytes over ClamAV INSTREAM TCP and return (clean_bool, signature_or_none)."""
    target = (host or _clamav_target()[0], port or _clamav_target()[1])
    with socket.create_connection(target, timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(b"zINSTREAM\0")
        view = memoryview(payload)
        for offset in range(0, len(view), _CHUNK_BYTES):
            chunk = view[offset:offset + _CHUNK_BYTES]
            sock.sendall(struct.pack("!I", len(chunk)))
            sock.sendall(chunk)
        sock.sendall(struct.pack("!I", 0))
        chunks = bytearray()
        while len(chunks) < 4096:
            piece = sock.recv(4096 - len(chunks))
            if not piece:
                break
            chunks.extend(piece)
            if b"\x00" in piece or b"\n" in piece:
                break
    reply = bytes(chunks).split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
    if reply == "stream: OK":
        return True, None
    found = _FOUND_RE.fullmatch(reply)
    if found:
        return False, found.group(1)
    raise RuntimeError(f"SCANNER_PROTOCOL_ERROR: {reply[:120]}")


def scan_pdf(body, *, host=None, port=None):
    """Scan PDF bytes and return the Core /v1/scan contract dictionary."""
    checksum = hashlib.sha256(body).hexdigest()
    clean, signature = scan_stream(body, host=host, port=port)
    result = {"clean": clean, "digest": checksum, "engine": "clamav"}
    if signature:
        result["signature"] = signature
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _respond(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        secret = os.environ.get("FAHEEM_SCANNER_TOKEN", "")
        if not secret:
            return False
        header = self.headers.get("Authorization", "")
        scheme, _, presented = header.partition(" ")
        return scheme == "Bearer" and bool(presented) and hmac.compare_digest(secret.encode(), presented.encode())

    def do_GET(self):
        if self.path != "/health":
            self._respond(404, {})
            return
        try:
            if ping_clamav():
                self._respond(200, {"status": "ok", "engine": "clamav"})
                return
        except (OSError, ValueError):
            pass
        self._respond(503, {"status": "unavailable"})

    def _drain_small_body(self, limit=4096):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return
        if 0 < size <= limit:
            self.rfile.read(size)

    def do_POST(self):
        if not self._authorized():
            self._drain_small_body()
            self._respond(403, {})
            return
        if self.path != "/v1/scan":
            self._drain_small_body()
            self._respond(404, {})
            return
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if ctype != "application/pdf":
            self._drain_small_body()
            self._respond(415, {"error": "UNSUPPORTED_MEDIA_TYPE"})
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self._respond(400, {"error": "INVALID_CONTENT_LENGTH"})
            return
        if size <= 0:
            self._respond(400, {"error": "EMPTY_PAYLOAD"})
            return
        if size > MAX_SCAN_BYTES:
            self._respond(413, {"error": "PAYLOAD_TOO_LARGE"})
            return
        self.connection.settimeout(25)
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                self._respond(400, {"error": "INCOMPLETE_BODY"})
                return
            self._respond(200, scan_pdf(body))
        except (OSError, ValueError, RuntimeError):
            self._respond(503, {"error": "SCANNER_UNAVAILABLE"})


if __name__ == "__main__":
    if not os.environ.get("FAHEEM_SCANNER_TOKEN"):
        raise SystemExit("Set FAHEEM_SCANNER_TOKEN")
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
