"""Private revision guide service with cited evidence and bounded generation."""

import json
import os
import re
import unicodedata
from http.client import HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import monotonic
from urllib.parse import urlsplit

from services.service_auth import ServiceAuthentication, response_signature


AUTHENTICATION = ServiceAuthentication()
PLAN_ACTIONS = {"recall", "explain", "apply", "check"}
ARABIC_VARIANTS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})
_UNSAFE_SOURCE_PATTERNS = re.compile(
    r"(ignore\s+(all\s+|previous\s+)?instructions|system\s*:|assistant\s*:|<\s*script|"
    r"تجاهل\s+(كل\s+)?(التعليمات|الأوامر|القواعد)|اتبع\s+الأوامر\s+التالية|تعليمات\s+النظام)",
    re.IGNORECASE,
)


def _is_safe_quote(quote):
    if any(unicodedata.category(ch) == "Cf" for ch in quote):
        return False
    if _UNSAFE_SOURCE_PATTERNS.search(quote):
        return False
    if re.search(r"@[A-Za-z0-9.-]+|[0-9]{7,}", quote):
        return False
    return True


def words(value):
    normalized = unicodedata.normalize("NFKC", value).translate(ARABIC_VARIANTS).casefold()
    normalized = "".join(char for char in normalized if char != "ـ" and unicodedata.category(char) not in {"Mn", "Cf"})
    return set(re.findall(r"\w+", normalized))


def provider_plan(items, model):
    url = urlsplit(os.environ.get("FAHEEM_GUIDE_PROVIDER_URL", ""))
    key = os.environ.get("FAHEEM_GUIDE_PROVIDER_TOKEN")
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment or not key:
        raise ValueError("provider unavailable")
    body = json.dumps({"version": "1.0", "model": model, "language": "ar", "max_output_tokens": 384,
        "actions": sorted(PLAN_ACTIONS), "max_steps": 6,
        "evidence": [{"index": index, "quote": item["quote"]} for index, item in enumerate(items)]}).encode()
    connection = HTTPSConnection(url.hostname, url.port, timeout=7)
    deadline = monotonic() + 8
    try:
        connection.request("POST", url.path or "/", body,
                           {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("provider rejected")
        chunks = bytearray()
        while monotonic() < deadline:
            chunk = response.read1(min(4096, 16385 - len(chunks)))
            if not chunk:
                return json.loads(chunks)
            chunks.extend(chunk)
            if len(chunks) > 16384:
                break
        raise ValueError("provider response limit")
    finally:
        connection.close()


def verified_plan(result, items, model):
    if not isinstance(result, dict) or not set(result) <= {"model_version", "steps"} or result.get("model_version") != model:
        raise ValueError("wrong model")
    steps = result.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("invalid study steps")
    seen = set()
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"action", "evidence"}:
            raise ValueError("invalid study step")
        action, index = step["action"], step["evidence"]
        if (not isinstance(action, str) or action not in PLAN_ACTIONS or type(index) is not int
                or not 0 <= index < len(items) or (action, index) in seen):
            raise ValueError("uncited study step")
        seen.add((action, index))
    return steps


def guide(request):
    topic = request["topic"]
    sources = request["sources"]
    if request["version"] not in {"1.0", "2.0"} or not isinstance(topic, str) or not 3 <= len(topic) <= 100 or len(sources) > 8:
        raise ValueError("invalid request")
    keywords = {word for word in words(topic) if len(word) >= 3}
    candidates = []
    for source in sources:
        if not isinstance(source["excerpt"], str) or len(source["excerpt"]) > 4000:
            raise ValueError("invalid source")
        for quote in re.split(r"(?<=[.!؟])\s+|[\r\n]+", source["excerpt"]):
            quote = quote.strip()
            score = len(keywords & words(quote))
            if score and 6 <= len(quote.encode()) <= 1000 and _is_safe_quote(quote):
                candidates.append((score, {"source_id": source["id"], "digest": source["digest"], "quote": quote}))
    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    items = [item for _, item in candidates[:8]]
    if request["version"] == "1.0" or not items:
        return {"model_version": "extractive-ar-v1", "items": items}
    model, approval = request["model_version"], request["approval"]
    if (not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", model)
            or model != os.environ.get("FAHEEM_GUIDE_MODEL_VERSION") or not approval
            or approval != os.environ.get("FAHEEM_GUIDE_MODEL_APPROVAL")):
        raise ValueError("provider not approved")
    steps = verified_plan(provider_plan(items, model), items, model)
    return {"model_version": model, "items": items, "steps": steps}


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

    def do_POST(self):
        token = os.environ.get("FAHEEM_GUIDE_TOKEN", "")
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Faheem-v1 "):
            self.respond(403, {})
            return
        if self.path != "/v1/guide":
            self.respond(404, {})
            return
        nonce = None
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 300_000:
                self.respond(413, {})
                return
            self.connection.settimeout(10)
            body = self.rfile.read(size)
            nonce = AUTHENTICATION.verify(token, self.path, body, authorization)
            if not nonce:
                self.respond(403, {})
                return
            response = guide(json.loads(body))
        except (KeyError, ValueError, TypeError):
            self.respond(422, {}, secret=token, nonce=nonce)
            return
        except (OSError, HTTPException):
            self.respond(503, {}, secret=token, nonce=nonce)
            return
        self.respond(200, response, secret=token, nonce=nonce)


if __name__ == "__main__":
    if not os.environ.get("FAHEEM_GUIDE_TOKEN"):
        raise SystemExit("Set FAHEEM_GUIDE_TOKEN")
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
