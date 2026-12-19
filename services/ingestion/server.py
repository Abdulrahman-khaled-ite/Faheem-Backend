import base64
import hashlib
import json
import os
import re
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

from extractor import extract, validate_teaching_pdf
from services.service_auth import ServiceAuthentication, response_signature


AUTHENTICATION = ServiceAuthentication()
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SAFE_CODE = re.compile(r"[A-Z0-9_]{3,64}")


class ExtractionJobRegistry:
    """Thread-safe bounded store coordinating Q197 asynchronous extraction tasks."""

    def __init__(self, *, max_jobs=256, max_workers=2):
        self._lock = threading.Lock()
        self._jobs = OrderedDict()
        self._max_jobs = max_jobs
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="faheem-extract")

    def _snapshot(self, entry):
        return {
            "schema_version": "1.0",
            "job_id": entry["job_id"],
            "attempt": entry["attempt"],
            "correlation_id": entry["correlation_id"],
            "status": entry["status"],
            "sequence": entry["sequence"],
            "error_code": entry["error_code"],
            "document_summary": entry["document_summary"],
            "artifact_ref": entry["artifact_ref"],
            "artifact_digest": entry["artifact_digest"],
        }

    def start(self, metadata, profile, pdf):
        key = (str(metadata["job_id"]), int(metadata["attempt"]))
        identity = (metadata["correlation_id"], metadata["profile_digest"], metadata["pdf_digest"])
        with self._lock:
            existing = self._jobs.get(key)
            if existing is not None:
                if existing["identity"] != identity:
                    return 409, {"code": "EXTRACTION_JOB_CONFLICT"}
                self._jobs.move_to_end(key)
                return 202, self._snapshot(existing)
            while len(self._jobs) >= self._max_jobs:
                evicted_key, evicted = self._jobs.popitem(last=False)
                if evicted["status"] in ("accepted", "running"):
                    self._jobs[evicted_key] = evicted
                    break
            entry = {
                "identity": identity,
                "job_id": metadata["job_id"],
                "attempt": metadata["attempt"],
                "correlation_id": metadata["correlation_id"],
                "status": "accepted",
                "sequence": 1,
                "error_code": None,
                "document_summary": None,
                "artifact_ref": None,
                "artifact_digest": None,
                "artifact_bytes": None,
            }
            self._jobs[key] = entry
            accepted_snapshot = self._snapshot(entry)
        self._pool.submit(self._run, key, dict(metadata), profile, pdf)
        return 202, accepted_snapshot

    def _run(self, key, metadata, profile, pdf):
        with self._lock:
            entry = self._jobs.get(key)
            if entry is None:
                return
            entry["status"] = "running"
            entry["sequence"] = 2
        try:
            manifest = extract(metadata, profile, pdf)
            body = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            checksum = hashlib.sha256(body).hexdigest()
            ref = uuid4().hex
            summary = manifest.get("document_summary")
        except Exception as error:
            code = str(error) if _SAFE_CODE.fullmatch(str(error)) else "EXTRACTION_INPUT_INVALID"
            with self._lock:
                entry = self._jobs.get(key)
                if entry is not None:
                    entry["status"] = "failed"
                    entry["sequence"] = 3
                    entry["error_code"] = code
            return
        with self._lock:
            entry = self._jobs.get(key)
            if entry is not None:
                entry["status"] = "completed"
                entry["sequence"] = 3
                entry["document_summary"] = summary
                entry["artifact_ref"] = ref
                entry["artifact_digest"] = checksum
                entry["artifact_bytes"] = body

    def status(self, job_id, attempt, correlation_id):
        key = (str(job_id), int(attempt))
        with self._lock:
            entry = self._jobs.get(key)
            if entry is None:
                return 404, {"code": "EXTRACTION_JOB_NOT_FOUND"}
            if entry["correlation_id"] != correlation_id:
                return 409, {"code": "EXTRACTION_CORRELATION_MISMATCH"}
            return 200, self._snapshot(entry)

    def artifact(self, job_id, attempt, correlation_id, artifact_ref, artifact_digest):
        key = (str(job_id), int(attempt))
        with self._lock:
            entry = self._jobs.get(key)
            if entry is None:
                return 404, None
            if (entry["correlation_id"] != correlation_id or entry["status"] != "completed"
                    or entry["artifact_ref"] != artifact_ref or entry["artifact_digest"] != artifact_digest):
                return 409, None
            return 200, entry["artifact_bytes"]


JOBS = ExtractionJobRegistry()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, *, secret=None, nonce=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if nonce:
            self.send_header("X-Faheem-Response-Signature", response_signature(secret, self.path, nonce, status, body))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def respond(self, status, data, *, secret=None, nonce=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, secret=secret, nonce=nonce)

    def _drain_small_body(self, limit=4096):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return
        if 0 < size <= limit:
            self.rfile.read(size)

    def do_GET(self):
        self.respond(200 if self.path == "/health" else 404, {})

    def do_POST(self):
        token = os.environ.get("FAHEEM_INGESTION_TOKEN", "")
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Faheem-v1 "):
            self._drain_small_body()
            self.respond(403, {})
            return
        if self.path not in {"/v1/extract", "/v1/extract/jobs", "/v1/extract/status", "/v1/extract/artifact", "/v1/validate-pdf"}:
            self._drain_small_body()
            self.respond(404, {})
            return
        nonce = None
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 23 * 1024 * 1024:
                self.respond(413, {})
                return
            self.connection.settimeout(20)
            body = self.rfile.read(size)
            nonce = AUTHENTICATION.verify(token, self.path, body, authorization)
            if not nonce:
                self.respond(403, {})
                return
            request = json.loads(body)
            if self.path in {"/v1/extract", "/v1/validate-pdf"}:
                pdf = base64.b64decode(request["pdf"], validate=True)
                if self.path == "/v1/validate-pdf":
                    self.respond(200, validate_teaching_pdf(request["pdf_digest"], pdf), secret=token, nonce=nonce)
                    return
                metadata = {key: request[key] for key in
                            ("schema_version", "job_id", "attempt", "revision_id", "profile_id", "pdf_digest")}
                if metadata["schema_version"] != "1.0":
                    raise ValueError("INVALID_CONTRACT_VERSION")
                self.respond(200, extract(metadata, request["profile"], pdf), secret=token, nonce=nonce)
                return
            if request.get("schema_version") != "1.0":
                raise ValueError("INVALID_CONTRACT_VERSION")
            if self.path == "/v1/extract/jobs":
                metadata = {key: request[key] for key in (
                    "schema_version", "job_id", "attempt", "correlation_id",
                    "revision_id", "profile_id", "profile_digest", "pdf_digest",
                )}
                if (not isinstance(metadata["correlation_id"], str) or not 1 <= len(metadata["correlation_id"]) <= 128
                        or not _DIGEST.fullmatch(str(metadata["profile_digest"]))
                        or not _DIGEST.fullmatch(str(metadata["pdf_digest"]))
                        or type(metadata["attempt"]) is not int or metadata["attempt"] < 1
                        or not isinstance(request["profile"], dict)):
                    raise ValueError("EXTRACTION_INPUT_INVALID")
                pdf = base64.b64decode(request["pdf"], validate=True)
                if not pdf.startswith(b"%PDF-") or hashlib.sha256(pdf).hexdigest() != metadata["pdf_digest"]:
                    raise ValueError("ARTIFACT_INTEGRITY_FAILED")
                status, payload = JOBS.start(metadata, request["profile"], pdf)
                self.respond(status, payload, secret=token, nonce=nonce)
                return
            correlation_id = request["correlation_id"]
            if self.path == "/v1/extract/status":
                status, payload = JOBS.status(request["job_id"], request["attempt"], correlation_id)
                self.respond(status, payload, secret=token, nonce=nonce)
                return
            status, raw = JOBS.artifact(
                request["job_id"], request["attempt"], correlation_id,
                request["artifact_ref"], request["artifact_digest"],
            )
            if raw is None:
                self.respond(status, {"code": "EXTRACTION_ARTIFACT_UNAVAILABLE"}, secret=token, nonce=nonce)
                return
            self._send(200, raw, secret=token, nonce=nonce)
        except (KeyError, ValueError, TypeError, RuntimeError, TimeoutError, ZeroDivisionError):
            self.respond(422, {"code": "EXTRACTION_INPUT_INVALID"}, secret=token, nonce=nonce)


if __name__ == "__main__":
    if not os.environ.get("FAHEEM_INGESTION_TOKEN"):
        raise SystemExit("Set FAHEEM_INGESTION_TOKEN")
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
