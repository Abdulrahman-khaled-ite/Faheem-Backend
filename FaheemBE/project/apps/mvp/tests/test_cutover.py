import base64
import hashlib
import hmac

from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from django.test import SimpleTestCase

from ..support import encoded, seal, unseal


class CutoverTest(SimpleTestCase):
    def test_reads_existing_envelopes_and_rejects_altered_ciphertext(self):
        key = b"d" * 32
        iv = b"i" * 16
        plaintext = b'[8888,"/stats",null]'
        pad = PKCS7(128).padder()
        encrypt = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        cipher = encrypt.update(pad.update(plaintext) + pad.finalize()) + encrypt.finalize()
        payload = {"iv": base64.b64encode(iv).decode(), "value": base64.b64encode(cipher).decode(), "tag": ""}
        payload["mac"] = hmac.new(key, (payload["iv"] + payload["value"]).encode(), hashlib.sha256).hexdigest()
        legacy = base64.b64encode(encoded(payload).encode())
        with self.assertRaises(InvalidToken):
            unseal(legacy)
        with self.settings(MVP_PREVIOUS_APP_KEY="base64:" + base64.b64encode(key).decode()):
            self.assertEqual(plaintext, unseal(legacy))
            payload["value"] = base64.b64encode(b"x" * len(cipher)).decode()
            with self.assertRaises(InvalidToken):
                unseal(base64.b64encode(encoded(payload).encode()))
        self.assertEqual(plaintext, unseal(seal(plaintext)))
