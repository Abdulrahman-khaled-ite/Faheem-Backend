import hmac
import time
from secrets import token_hex

import httpx

from .support import digest, encoded


def request_json(url, path, key, payload, timeout):
    body = encoded(payload).encode("utf-8")
    timestamp, nonce = str(int(time.time())), token_hex(16)
    message = f"faheem-v1:request:POST:{path}:{timestamp}:{nonce}:{digest(body)}"
    signature = hmac.digest(key.encode(), message.encode(), "sha256").hex()
    response = httpx.post(url.rstrip("/") + path, content=body,
        headers={"Authorization": f"Faheem-v1 {timestamp}.{nonce}.{signature}", "Content-Type": "application/json"},
        timeout=timeout)
    message = f"faheem-v1:response:{path}:{nonce}:{response.status_code}:{digest(response.content)}"
    expected = hmac.digest(key.encode(), message.encode(), "sha256").hex().encode()
    if not hmac.compare_digest(expected, response.headers.get("X-Faheem-Response-Signature", "").encode()):
        raise ValueError("SERVICE_RESPONSE_UNAUTHENTICATED")
    return response
