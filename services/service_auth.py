import hashlib
import hmac
import re
import time


_HEADER = re.compile(r"Faheem-v1 ([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})")


class ServiceAuthentication:
    def __init__(self):
        self.used = {}

    def verify(self, secret, path, body, header):
        ticket = _HEADER.fullmatch(header)
        if not secret or not ticket:
            return None
        timestamp, nonce, presented = ticket.groups()
        now = int(time.time())
        if abs(now - int(timestamp)) > 60:
            return None
        message = f"faheem-v1:request:POST:{path}:{timestamp}:{nonce}:{hashlib.sha256(body).hexdigest()}"
        signature = hmac.digest(secret.encode(), message.encode(), "sha256").hex()
        if not hmac.compare_digest(signature, presented):
            return None
        self.used = {key: expiry for key, expiry in self.used.items() if expiry >= now}
        if nonce in self.used or len(self.used) >= 2048:
            return None
        self.used[nonce] = int(timestamp) + 60
        return nonce


def response_signature(secret, path, nonce, status, body):
    message = f"faheem-v1:response:{path}:{nonce}:{status}:{hashlib.sha256(body).hexdigest()}"
    return hmac.digest(secret.encode(), message.encode(), "sha256").hex()
