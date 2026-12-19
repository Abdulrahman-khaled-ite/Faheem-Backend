"""Zero-platform-cost Syrian mobile ownership verification gateway for Faheem (U04).

Implements Core's ApprovedPhoneVerifier HTTPS JSON contract:
  - GET  /health
  - POST /v1/challenges        {phone, challenge}
  - POST /v1/challenges/verify {phone, challenge, proof}

Plus zero-cost inbound Android SIM / GSM gateway hook for reverse_sms mode:
  - POST /v1/inbound/sms       {sender, text, message_id}

Supported verification modes (FAHEEM_PHONE_VERIFIER_MODE):
  - reverse_sms (default): Student proves ownership by sending a short proof token
    from their Syrian 09xxxxxxxx SIM to the platform's gateway number (0 outbound cost).
  - android_sms_gateway: Dispatches a generated OTP via an approved HTTPS self-hosted
    Android SIM gateway (local bundle / campus SIM, zero per-API provider fee).
  - upstream_https: Relays /v1/challenges and /v1/challenges/verify to an external HTTPS verifier.
"""

from collections import OrderedDict
import hashlib
import hmac
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import secrets
import ssl
import threading
import time
from urllib.parse import urlsplit


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_CHALLENGE_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_SYRIAN_LOCAL_RE = re.compile(r"\A09[0-9]{8}\Z")
_CODE_TOKEN_RE = re.compile(r"FH-[0-9]{6}|[0-9]{6}")
_VALID_MODES = {"reverse_sms", "android_sms_gateway", "upstream_https"}


def normalize_syrian_phone(raw):
    """Normalize local or international Syrian numbers (+963 / 00963 / 09) to 09xxxxxxxx."""
    if not isinstance(raw, str):
        raise ValueError("INVALID_SYRIAN_PHONE")
    cleaned = re.sub(r"[\s().-]+", "", raw.strip().translate(_ARABIC_DIGITS))
    if cleaned.startswith("+963"):
        cleaned = "0" + cleaned[4:]
    elif cleaned.startswith("00963"):
        cleaned = "0" + cleaned[5:]
    elif cleaned.startswith("963") and len(cleaned) == 12:
        cleaned = "0" + cleaned[3:]
    if not _SYRIAN_LOCAL_RE.fullmatch(cleaned):
        raise ValueError("INVALID_SYRIAN_PHONE")
    return cleaned


def _hash_secret(challenge, code):
    return hashlib.sha256(f"{challenge}:{code}".encode("utf-8")).hexdigest()


def _extract_proof(raw):
    """Extract normalized proof code from user input or inbound SMS text."""
    if not isinstance(raw, str):
        return ""
    text = raw.strip().translate(_ARABIC_DIGITS).upper()
    if len(text) > 150:
        return ""
    match = _CODE_TOKEN_RE.search(text)
    if match:
        token = match.group(0)
        return token[3:] if token.startswith("FH-") else token
    return text


def _post_https_json(url_value, bearer_token, payload, *, timeout=8):
    parts = urlsplit(url_value or "")
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or not bearer_token):
        raise OSError("GATEWAY_UNCONFIGURED")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    conn = HTTPSConnection(parts.hostname, parts.port, timeout=timeout)
    try:
        target = parts.path or "/"
        if parts.query:
            target = f"{target}?{parts.query}"
        conn.request("POST", target, body=body, headers={
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
        })
        resp = conn.getresponse()
        raw = resp.read(16_385)
        if not 200 <= resp.status < 300:
            raise OSError(f"UPSTREAM_STATUS_{resp.status}")
        return json.loads(raw) if raw else {}
    except (ValueError, OSError, HTTPException) as err:
        raise OSError("GATEWAY_UNAVAILABLE") from err
    finally:
        conn.close()


class ChallengeStore:
    """Thread-safe, bounded single-use phone challenge store."""

    def __init__(self, *, max_entries=4096, ttl_seconds=600, max_attempts=5):
        self._lock = threading.Lock()
        self._items = OrderedDict()
        self._inbound_ids = OrderedDict()
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.max_attempts = max_attempts

    def _evict(self, now):
        expired = [k for k, v in self._items.items() if v["expires_at"] <= now]
        for k in expired:
            del self._items[k]
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)
        while len(self._inbound_ids) > self.max_entries:
            self._inbound_ids.popitem(last=False)

    def create(self, phone, challenge, *, mode, now=None):
        phone = normalize_syrian_phone(phone)
        if not isinstance(challenge, str) or not _CHALLENGE_RE.fullmatch(challenge):
            raise ValueError("INVALID_CHALLENGE")
        now = time.monotonic() if now is None else now
        code = f"{secrets.randbelow(1_000_000):06d}"
        entry = {
            "phone": phone,
            "mode": mode,
            "code_hash": _hash_secret(challenge, code),
            "created_at": now,
            "expires_at": now + self.ttl_seconds,
            "attempts": 0,
            "inbound_confirmed": False,
            "inbound_digest": None,
            "verified": False,
        }
        with self._lock:
            self._evict(now)
            self._items[challenge] = entry
            self._items.move_to_end(challenge)
        return code

    def record_inbound_sms(self, sender, text, message_id="", *, now=None):
        phone = normalize_syrian_phone(sender)
        proof = _extract_proof(text)
        if not proof:
            return {"matched": False}
        now = time.monotonic() if now is None else now
        msg_digest = hashlib.sha256(f"{phone}:{message_id}:{proof}".encode("utf-8")).hexdigest()[:24]
        with self._lock:
            self._evict(now)
            if message_id and message_id in self._inbound_ids:
                return {"matched": True, "duplicate": True}
            for challenge, entry in reversed(self._items.items()):
                if entry["phone"] != phone or entry["verified"] or entry["mode"] != "reverse_sms":
                    continue
                if hmac.compare_digest(entry["code_hash"], _hash_secret(challenge, proof)):
                    entry["inbound_confirmed"] = True
                    entry["inbound_digest"] = msg_digest
                    if message_id:
                        self._inbound_ids[message_id] = now
                    return {"matched": True, "duplicate": False}
        return {"matched": False}

    def verify(self, phone, challenge, proof, *, now=None):
        phone = normalize_syrian_phone(phone)
        if not isinstance(challenge, str) or not _CHALLENGE_RE.fullmatch(challenge):
            return {"verified": False}
        extracted = _extract_proof(proof)
        if not extracted:
            return {"verified": False}
        now = time.monotonic() if now is None else now
        with self._lock:
            self._evict(now)
            entry = self._items.get(challenge)
            if not entry or entry["phone"] != phone or entry["verified"]:
                return {"verified": False}
            if entry["attempts"] >= self.max_attempts:
                del self._items[challenge]
                return {"verified": False}
            entry["attempts"] += 1
            if entry["mode"] == "reverse_sms" and not entry["inbound_confirmed"]:
                return {"verified": False}
            expected = entry["code_hash"]
            presented = _hash_secret(challenge, extracted)
            if not hmac.compare_digest(expected, presented):
                if entry["attempts"] >= self.max_attempts:
                    del self._items[challenge]
                return {"verified": False}
            entry["verified"] = True
            del self._items[challenge]
            suffix = entry["inbound_digest"] or hashlib.sha256(f"{phone}:{challenge}".encode("utf-8")).hexdigest()[:24]
            return {"verified": True, "evidence_ref": f"u04:{entry['mode']}:{suffix}"}


STORE = ChallengeStore()


def verifier_mode():
    mode = os.environ.get("FAHEEM_PHONE_VERIFIER_MODE", "reverse_sms").strip().lower()
    return mode if mode in _VALID_MODES else "reverse_sms"


def start_challenge(phone, challenge, *, store=None):
    store = store or STORE
    mode = verifier_mode()
    if mode == "upstream_https":
        base = os.environ.get("FAHEEM_UPSTREAM_VERIFIER_URL", "").rstrip("/")
        token = os.environ.get("FAHEEM_UPSTREAM_VERIFIER_TOKEN", "")
        return _post_https_json(f"{base}/v1/challenges", token, {"phone": normalize_syrian_phone(phone), "challenge": challenge})
    code = store.create(phone, challenge, mode=mode)
    if mode == "android_sms_gateway":
        gateway_url = os.environ.get("FAHEEM_SMS_GATEWAY_URL", "")
        gateway_token = os.environ.get("FAHEEM_SMS_GATEWAY_TOKEN", "")
        _post_https_json(gateway_url, gateway_token, {
            "phone": normalize_syrian_phone(phone),
            "message": f"رمز التحقق الخاص بمنصة فهيم: {code}",
        })
        return {"status": "sent", "mode": mode}
    return {"status": "awaiting_inbound_sms", "mode": mode}


def verify_challenge(phone, challenge, proof, *, store=None):
    store = store or STORE
    mode = verifier_mode()
    if mode == "upstream_https":
        base = os.environ.get("FAHEEM_UPSTREAM_VERIFIER_URL", "").rstrip("/")
        token = os.environ.get("FAHEEM_UPSTREAM_VERIFIER_TOKEN", "")
        return _post_https_json(f"{base}/v1/challenges/verify", token, {
            "phone": normalize_syrian_phone(phone), "challenge": challenge, "proof": proof,
        })
    return store.verify(phone, challenge, proof)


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

    def _drain_small_body(self, limit=4096):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return
        if 0 < size <= limit:
            self.rfile.read(size)

    def _authorized(self, env_key):
        secret = os.environ.get(env_key, "")
        if not secret:
            return False
        scheme, _, presented = self.headers.get("Authorization", "").partition(" ")
        return scheme == "Bearer" and bool(presented) and hmac.compare_digest(secret.encode(), presented.encode())

    def do_GET(self):
        if self.path != "/health":
            self._respond(404, {})
            return
        mode = verifier_mode()
        if mode == "android_sms_gateway" and (
            not os.environ.get("FAHEEM_SMS_GATEWAY_URL", "").startswith("https://")
            or not os.environ.get("FAHEEM_SMS_GATEWAY_TOKEN")
        ):
            self._respond(503, {"status": "unavailable", "mode": mode})
            return
        if mode == "upstream_https" and (
            not os.environ.get("FAHEEM_UPSTREAM_VERIFIER_URL", "").startswith("https://")
            or not os.environ.get("FAHEEM_UPSTREAM_VERIFIER_TOKEN")
        ):
            self._respond(503, {"status": "unavailable", "mode": mode})
            return
        self._respond(200, {"status": "ok", "mode": mode})

    def do_POST(self):
        env_key = "FAHEEM_INBOUND_SMS_TOKEN" if self.path == "/v1/inbound/sms" else "FAHEEM_PHONE_VERIFIER_TOKEN"
        if not self._authorized(env_key):
            self._drain_small_body()
            self._respond(403, {})
            return
        if self.path not in {"/v1/challenges", "/v1/challenges/verify", "/v1/inbound/sms"}:
            self._drain_small_body()
            self._respond(404, {})
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self._respond(400, {"error": "INVALID_CONTENT_LENGTH"})
            return
        if not 0 < size <= 16_384:
            self._drain_small_body()
            self._respond(413 if size > 16_384 else 400, {"error": "INVALID_BODY_SIZE"})
            return
        self.connection.settimeout(10)
        try:
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("INVALID_JSON")
            if self.path == "/v1/challenges":
                self._respond(200, start_challenge(payload.get("phone"), payload.get("challenge")))
                return
            if self.path == "/v1/challenges/verify":
                self._respond(200, verify_challenge(
                    payload.get("phone"), payload.get("challenge"), payload.get("proof"),
                ))
                return
            self._respond(200, STORE.record_inbound_sms(
                payload.get("sender"), payload.get("text"), str(payload.get("message_id") or ""),
            ))
        except ValueError:
            self._respond(422, {"error": "INVALID_VERIFICATION_INPUT"})
        except OSError:
            self._respond(503, {"error": "VERIFIER_UNAVAILABLE"})


def run_server():
    if not os.environ.get("FAHEEM_PHONE_VERIFIER_TOKEN"):
        raise SystemExit("Set FAHEEM_PHONE_VERIFIER_TOKEN")
    cert = os.environ.get("FAHEEM_VERIFIER_TLS_CERT", "")
    key = os.environ.get("FAHEEM_VERIFIER_TLS_KEY", "")
    port = int(os.environ.get("FAHEEM_PHONE_VERIFIER_PORT", "8443" if cert and key else "8080"))
    httpd = HTTPServer(("0.0.0.0", port), Handler)
    if cert and key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=cert, keyfile=key)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    httpd.serve_forever()


if __name__ == "__main__":
    run_server()
