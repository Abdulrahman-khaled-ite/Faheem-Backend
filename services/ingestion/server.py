import base64
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from extractor import extract, validate_teaching_pdf
from services.service_auth import ServiceAuthentication, response_signature


AUTHENTICATION = ServiceAuthentication()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, data, *, secret=None, nonce=None):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if nonce:
            self.send_header("X-Faheem-Response-Signature", response_signature(secret, self.path, nonce, status, body))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.respond(200 if self.path == "/health" else 404, {})

    def do_POST(self):
        token = os.environ.get("FAHEEM_INGESTION_TOKEN", "")
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Faheem-v1 "):
            self.respond(403, {})
            return
        if self.path not in {"/v1/extract", "/v1/validate-pdf"}:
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
            pdf = base64.b64decode(request["pdf"], validate=True)
            if self.path == "/v1/validate-pdf":
                response = validate_teaching_pdf(request["pdf_digest"], pdf)
            else:
                metadata = {key: request[key] for key in
                            ("schema_version", "job_id", "attempt", "revision_id", "profile_id", "pdf_digest")}
                if metadata["schema_version"] != "1.0":
                    raise ValueError("INVALID_CONTRACT_VERSION")
                response = extract(metadata, request["profile"], pdf)
        except (KeyError, ValueError, TypeError, RuntimeError, TimeoutError, ZeroDivisionError):
            self.respond(422, {"code": "EXTRACTION_INPUT_INVALID"}, secret=token, nonce=nonce)
            return
        self.respond(200, response, secret=token, nonce=nonce)


if __name__ == "__main__":
    if not os.environ.get("FAHEEM_INGESTION_TOKEN"):
        raise SystemExit("Set FAHEEM_INGESTION_TOKEN")
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
