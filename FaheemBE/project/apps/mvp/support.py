import hashlib
import hmac
import json
import os
import re
import tempfile
import unicodedata
from base64 import b64decode, urlsafe_b64encode
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from psycopg import sql
from psycopg.types.json import Jsonb


class Rejected(Exception):
    def __init__(self, status, code=None):
        self.status = status
        self.code = code
        super().__init__(code or str(status))


def require(condition, status, code=None):
    if not condition:
        raise Rejected(status, code)


_DISABLED_POLICY_VALUES = {"", "0", "false", "off", "no", "none", "disabled", "denied"}


def config(name):
    return settings.MVP_CONFIG[name]


def is_policy_approved(value):
    if not isinstance(value, str):
        return bool(value)
    return value.strip().lower() not in _DISABLED_POLICY_VALUES


def encoded(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), cls=DjangoJSONEncoder)


def digest(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def _value(column, value):
    if isinstance(value, UUID):
        return str(value)
    if column.type_code in (114, 3802) and isinstance(value, str):
        return json.loads(value)
    return value


def iter_rows(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        columns = cursor.description
        for row in cursor:
            yield {column.name: _value(column, value) for column, value in zip(columns, row)}


def query(statement, params=()):
    return list(iter_rows(statement, params))


def one(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        row = cursor.fetchone()
        if row is None:
            return None
        return {column.name: _value(column, value) for column, value in zip(cursor.description, row)}


def execute(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.rowcount


def insert(table, values, *, returning=None, ignore=False):
    # Identifiers are quoted independently of values. Table names are selected by the application.
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier("faheem_mvp", table),
        sql.SQL(", ").join(map(sql.Identifier, values)),
        sql.SQL(", ").join(sql.Placeholder() for _ in values),
    )
    if ignore:
        statement += sql.SQL(" ON CONFLICT DO NOTHING")
    if returning:
        statement += sql.SQL(" RETURNING {}").format(sql.Identifier(returning))
        row = one(statement, tuple(values.values()))
        return row[returning] if row else None
    return execute(statement, tuple(values.values()))


def json_value(value):
    return Jsonb(value, dumps=encoded)


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})


def digits(value):
    return value.translate(_DIGITS)


def arabic_key(value):
    normalized = unicodedata.normalize("NFKC", digits(value)).translate(_LETTERS).lower()
    return " ".join("".join(
        char for char in normalized if char != "ـ" and unicodedata.category(char) not in {"Mn", "Cf"}
    ).split())


def like_pattern(value):
    return re.sub(r"([\\%_])", r"\\\1", arabic_key(value))


def _cipher():
    key = hashlib.sha256(("faheem:mvp:" + settings.SECRET_KEY).encode()).digest()
    return Fernet(urlsafe_b64encode(key))


def seal(value):
    return _cipher().encrypt(value).decode("ascii")


def unseal(value):
    try:
        return _cipher().decrypt(value)
    except InvalidToken:
        previous = settings.MVP_PREVIOUS_APP_KEY
        if not previous:
            raise
        return _unseal_previous(value, previous)


def _unseal_previous(value, previous):
    # Existing queued payloads use an authenticated AES-256-CBC envelope. Every new write uses Fernet.
    try:
        key = b64decode(previous[7:], validate=True) if previous.startswith("base64:") else previous.encode()
        if len(key) != 32:
            raise ValueError
        envelope = json.loads(b64decode(value, validate=True))
        iv, ciphertext, tag = (envelope[key] for key in ("iv", "value", "mac"))
        if not all(isinstance(part, str) for part in (iv, ciphertext, tag)) or envelope.get("tag"):
            raise ValueError
        expected = hmac.new(key, (iv + ciphertext).encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, tag):
            raise ValueError
        cipher = Cipher(algorithms.AES(key), modes.CBC(b64decode(iv, validate=True))).decryptor()
        padded = cipher.update(b64decode(ciphertext, validate=True)) + cipher.finalize()
        unpad = PKCS7(128).unpadder()
        return unpad.update(padded) + unpad.finalize()
    except (KeyError, TypeError, ValueError):
        raise InvalidToken from None


def private_path(*parts):
    root = settings.MVP_PRIVATE_ROOT.resolve()
    result = root.joinpath(*map(str, parts)).resolve()
    if not result.is_relative_to(root):
        raise ValueError("Invalid private storage path")
    return result


def store_private(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with handle:
            handle.write(data)
        os.replace(handle.name, path)
    finally:
        if os.path.exists(handle.name):
            os.unlink(handle.name)


def recovery_held():
    return config("recovery_hold") or private_path("recovery-hold").is_file()
