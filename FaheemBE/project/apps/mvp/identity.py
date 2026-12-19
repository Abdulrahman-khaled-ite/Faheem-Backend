import hmac
import re
import secrets
import unicodedata
from datetime import timedelta
from typing import Protocol
from uuid import uuid4

import bcrypt
import httpx
from cryptography.fernet import InvalidToken
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils.timezone import now

from .http import rate_limit
from .publication import emit
from .support import (
    Rejected, arabic_key, config, digest, digits, execute, insert, is_policy_approved,
    like_pattern, one, query, recovery_held, require, seal, unseal,
)


EVIDENCE = re.compile(r"[A-Za-z0-9_.:/-]{1,150}")
TOKEN = re.compile(r"[a-f0-9]{64}")
_DUMMY_HASH = "$2y$12$N/paED7FHrua2wjH7NDsTO79pIynjlEJXYySe1My02JjoXnt5AiC."


class PhoneOwnershipVerifier(Protocol):
    def start(self, phone: str, challenge: str) -> None: ...
    def verify(self, phone: str, challenge: str, proof: str) -> str | None: ...


class ApprovedPhoneVerifier:
    def _request(self, path, phone, challenge, *, starting=False, **extra):
        url, token = config("phone_verifier_url"), config("phone_verifier_token")
        require(config("phone_verifier_approval") and url.startswith("https://") and token, 503)
        try:
            result = httpx.post(url.rstrip("/") + path, headers={"Authorization": f"Bearer {token}"},
                                json={"phone": phone, "challenge": challenge, **extra}, timeout=8)
            require(not result.is_server_error and not result.is_redirect, 503)
            if starting:
                require(result.is_success, 503, "PHONE_CHALLENGE_UNAVAILABLE")
                return {}
            data = result.json() if result.is_success and result.content else {}
            require(isinstance(data, dict), 503)
            return data
        except (httpx.HTTPError, ValueError):
            require(False, 503)

    def start(self, phone, challenge):
        self._request("/v1/challenges", phone, challenge, starting=True)

    def verify(self, phone, challenge, proof):
        data = self._request("/v1/challenges/verify", phone, challenge, proof=proof)
        reference = data.get("evidence_ref")
        if data.get("verified") is True and isinstance(reference, str) and EVIDENCE.fullmatch(reference):
            return reference
        return None


def phone_number(value):
    value = digits(value.strip())
    require(re.fullmatch(r"09[0-9]{8}", value), 422, "INVALID_SYRIAN_PHONE")
    return value


def audit(action, actor, subject, evidence=None):
    insert("security_audit", {"action": action, "actor_id": actor,
                             "subject_ref": str(subject), "evidence_ref": evidence})


def challenge(kind, account=None, phone=None, *, telegram_id=None):
    token = secrets.token_hex(32)
    ttl = timedelta(minutes=config("challenge_ttl_minutes"))
    insert("identity_challenges", {"digest": digest(token), "kind": kind, "account_id": account,
        "phone": phone, "expires_at": now() + ttl, "telegram_id": telegram_id,
        "encrypted_nonce": seal(token.encode()) if telegram_id is not None else None})
    return token


def _consume(kind, token, phone=None):
    hashed = digest(token)
    row = one("SELECT * FROM faheem_mvp.identity_challenges WHERE digest=%s AND kind=%s FOR UPDATE", (hashed, kind))
    require(row and (phone is None or phone == row["phone"])
            and row["consumed_at"] is None and row["expires_at"] > now(), 422)
    execute("""
        UPDATE faheem_mvp.identity_challenges SET consumed_at=now(),encrypted_nonce=NULL,verified_evidence=NULL WHERE digest=%s
    """, (hashed,))
    return row


def _new_session(account):
    token = secrets.token_hex(32)
    insert("student_sessions", {"digest": digest(token), "account_id": account,
                                "expires_at": now() + timedelta(hours=config("session_hours"))})
    return token


def _password(password):
    require(12 <= len(password.encode()) <= 72 and "\x00" not in password, 422)
    return make_password(password)


def _valid_password(password, encoded):
    if len(password.encode()) > 72 or "\x00" in password:
        return False
    if encoded.startswith(("$2y$", "$2b$", "$2a$")):
        try:
            return bcrypt.checkpw(password.encode(), encoded.encode())
        except ValueError:
            return False
    return check_password(password, encoded)


def begin_registration(phone, verifier=None):
    phone = phone_number(phone)
    rate_limit(f"phone-ownership:{phone}", 3)
    verifier = verifier or ApprovedPhoneVerifier()
    with transaction.atomic():
        token = challenge("phone", phone=phone)
        verifier.start(phone, token)
    return token


def _registration_password(name, password):
    words = re.split("[ -]", name)
    require(len(name) <= 150 and 2 <= len(words) <= 10 and all(word and all(
        unicodedata.category(char)[0] in {"L", "M"} for char in word
    ) for word in words), 422)
    return _password(password)


def _create_verified_account(phone, name, password_hash, evidence, *, telegram_id=None):
    account = insert("student_accounts", {"phone": phone, "display_name": name,
        "password_hash": password_hash, "phone_evidence_ref": evidence}, returning="id", ignore=True)
    require(account, 422)
    if telegram_id is not None:
        require(insert("telegram_bindings", {"account_id": account, "telegram_id": telegram_id}, ignore=True), 409)
        audit("telegram_bound", account, account)
    audit("student_registered", account, account)
    emit("AdministrativeNotificationRequired", f"registration:{account}", {"code": "STUDENT_REGISTERED"},
         now() + timedelta(minutes=config("alert_window_minutes")))
    return account, _new_session(account)


def _validate_candidate_choice(record_mode, candidate):
    require(not (record_mode == "provisional" and candidate), 422)
    if candidate:
        record_mode = record_mode or "candidate"
    require(record_mode in (None, "provisional", "candidate"), 422)
    require(record_mode != "candidate" or (isinstance(candidate, str) and TOKEN.fullmatch(candidate)), 422)
    return record_mode


def _verify_challenge_proof(phone, token, proof, verifier=None):
    token_digest = digest(token)
    row = one("""
        SELECT verified_evidence FROM faheem_mvp.identity_challenges
        WHERE digest=%s AND kind='phone' AND telegram_id IS NULL AND phone=%s
          AND consumed_at IS NULL AND expires_at>now()
    """, (token_digest, phone))
    require(row, 422)
    if row["verified_evidence"]:
        return row["verified_evidence"]
    require(isinstance(proof, str) and 1 <= len(proof) <= 150 and proof.isprintable(), 422)
    require(_reserve_phone_proof(token_digest), 429, "PHONE_PROOF_LIMIT_EXCEEDED")
    evidence = (verifier or ApprovedPhoneVerifier()).verify(phone, token, proof)
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    execute("""
        UPDATE faheem_mvp.identity_challenges SET verified_evidence=%s
        WHERE digest=%s AND verified_evidence IS NULL AND consumed_at IS NULL
    """, (evidence, token_digest))
    return evidence


def _insert_provisional_record(account, name):
    require(config("academic_claims"), 503)
    require(2 <= len(re.split("[ -]", name)) <= 10 and 3 <= len(name) <= 150
            and all(char in " -" or char.isspace() or unicodedata.category(char)[0] in "LM" for char in name), 422)
    record = insert("academic_records", {"official_name": name, "normalized_name": arabic_key(name),
                                         "provenance": "user_submitted"}, returning="id")
    insert("academic_account_links", {"account_id": account, "academic_record_id": record, "evidence_ref": "self-declaration"})
    return record


def _apply_activation_record(account, name, *, challenge_digest=None, record_mode=None, candidate=None):
    if record_mode is None:
        return None
    if record_mode == "provisional":
        record = _insert_provisional_record(account, name)
        audit("provisional_record_linked", account, record)
        return record
    require(claim_candidate_mode(), 503)
    require(challenge_digest and isinstance(candidate, str) and TOKEN.fullmatch(candidate), 422)
    hashed = digest(candidate)
    row = one("""
        SELECT record_id,match_basis,match_count FROM faheem_mvp.claim_candidates
        WHERE digest=%s AND challenge_digest=%s AND expires_at>now() AND consumed_at IS NULL FOR UPDATE
    """, (hashed, challenge_digest))
    require(row and _official_record(row["record_id"], lock=True), 422)
    claim = _pending_claim(account, row["record_id"], match_basis=row["match_basis"], match_count=row["match_count"])
    execute("UPDATE faheem_mvp.claim_candidates SET consumed_at=now(), account_id=%s WHERE digest=%s", (account, hashed))
    audit("academic_candidate_claim_requested", account, claim)
    return claim


def register(phone, name, password, token, proof=None, verifier=None, *, record_mode=None, candidate=None):
    phone = phone_number(phone)
    require(TOKEN.fullmatch(token), 422)
    record_mode = _validate_candidate_choice(record_mode, candidate)
    password_hash = _registration_password(name, password)
    evidence = _verify_challenge_proof(phone, token, proof, verifier=verifier)
    token_digest = digest(token)
    with transaction.atomic():
        row = one("""
            SELECT digest FROM faheem_mvp.identity_challenges
            WHERE digest=%s AND kind='phone' AND telegram_id IS NULL AND phone=%s
              AND consumed_at IS NULL AND expires_at>now() FOR UPDATE
        """, (token_digest, phone))
        require(row, 422)
        account, session = _create_verified_account(phone, name, password_hash, evidence)
        _apply_activation_record(account, name, challenge_digest=token_digest, record_mode=record_mode, candidate=candidate)
        execute("""
            UPDATE faheem_mvp.identity_challenges SET consumed_at=now(), encrypted_nonce=NULL, verified_evidence=NULL
            WHERE digest=%s
        """, (token_digest,))
        return session


def _reserve_phone_proof(reference, kind="phone"):
    return execute("""
        UPDATE faheem_mvp.identity_challenges SET proof_attempts=proof_attempts+1
        WHERE digest=%s AND kind=%s AND consumed_at IS NULL AND verified_evidence IS NULL
          AND expires_at>now() AND proof_attempts<%s
    """, (reference, kind, config("phone_proof_attempts")))


def begin_telegram_registration(telegram_id, phone, verifier=None):
    require(config("phone_verifier_approval"), 503)
    phone = phone_number(phone)
    rate_limit(f"phone-ownership:{phone}", 3)
    with transaction.atomic():
        execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"telegram-onboarding:{telegram_id}",))
        require(not telegram_account(telegram_id), 409)
        execute("""
            UPDATE faheem_mvp.identity_challenges SET consumed_at=now(),encrypted_nonce=NULL,verified_evidence=NULL
            WHERE telegram_id=%s AND consumed_at IS NULL
        """, (telegram_id,))
        token = challenge("phone", phone=phone, telegram_id=telegram_id)
        (verifier or ApprovedPhoneVerifier()).start(phone, token)


@transaction.atomic
def verify_telegram_registration(telegram_id, proof, verifier=None):
    require(config("phone_verifier_approval"), 503)
    require(1 <= len(proof) <= 150 and proof.isprintable(), 422)
    row = one("""
        SELECT digest,phone,encrypted_nonce FROM faheem_mvp.identity_challenges
        WHERE telegram_id=%s AND kind='phone' AND consumed_at IS NULL
          AND expires_at>now() AND verified_evidence IS NULL FOR UPDATE
    """, (telegram_id,))
    require(row and row["encrypted_nonce"], 422)
    require(_reserve_phone_proof(row["digest"]), 429, "PHONE_PROOF_LIMIT_EXCEEDED")
    try:
        token = unseal(row["encrypted_nonce"]).decode()
    except InvalidToken:
        require(False, 422)
    try:
        evidence = (verifier or ApprovedPhoneVerifier()).verify(row["phone"], token, proof)
    except Rejected as error:
        if error.status != 503:
            raise
        return None
    if not isinstance(evidence, str) or not EVIDENCE.fullmatch(evidence):
        return None
    completion = secrets.token_hex(32)
    execute("""
        UPDATE faheem_mvp.identity_challenges SET digest=%s,verified_evidence=%s,encrypted_nonce=NULL WHERE digest=%s
    """, (digest(completion), evidence, row["digest"]))
    return completion


@transaction.atomic
def finish_telegram_registration(token, name, password, *, record_mode=None, candidate=None):
    require(config("phone_verifier_approval"), 503)
    record_mode = _validate_candidate_choice(record_mode, candidate)
    token_digest = digest(token) if isinstance(token, str) and TOKEN.fullmatch(token) else None
    require(token_digest and one("""
        SELECT 1 FROM faheem_mvp.identity_challenges
        WHERE digest=%s AND kind='phone' AND telegram_id IS NOT NULL AND verified_evidence IS NOT NULL
          AND expires_at>now() AND consumed_at IS NULL
    """, (token_digest,)), 422)
    password_hash = _registration_password(name, password)
    row = one("""
        SELECT phone, verified_evidence, telegram_id FROM faheem_mvp.identity_challenges
        WHERE digest=%s AND kind='phone' FOR UPDATE
    """, (token_digest,))
    account, session = _create_verified_account(
        row["phone"], name, password_hash, row["verified_evidence"], telegram_id=row["telegram_id"]
    )
    _apply_activation_record(account, name, challenge_digest=token_digest, record_mode=record_mode, candidate=candidate)
    execute("""
        UPDATE faheem_mvp.identity_challenges SET consumed_at=now(), encrypted_nonce=NULL, verified_evidence=NULL
        WHERE digest=%s
    """, (token_digest,))
    return session


def login(phone, password):
    phone = phone_number(phone)
    rate_limit(f"phone-login:{phone}", config("login_phone_limit"))
    account = one("SELECT id, password_hash FROM faheem_mvp.student_accounts WHERE phone=%s", (phone,))
    valid = _valid_password(password, account["password_hash"] if account else _DUMMY_HASH)
    require(valid and account, 401, "INVALID_CREDENTIALS")
    with transaction.atomic():
        locked = one("SELECT password_hash FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account["id"],))
        require(locked and hmac.compare_digest(locked["password_hash"], account["password_hash"]), 401)
        if locked["password_hash"].startswith(("$2y$", "$2b$", "$2a$")):
            execute("UPDATE faheem_mvp.student_accounts SET password_hash=%s WHERE id=%s", (make_password(password), account["id"]))
        return _new_session(account["id"])


_SESSION_REFRESH_SQL = """
    UPDATE faheem_mvp.student_sessions SET last_used_at=now()
    WHERE digest=%s AND expires_at>now() AND last_used_at>%s RETURNING account_id
"""


def _session_refresh_params(token):
    require(isinstance(token, str) and TOKEN.fullmatch(token), 401)
    return digest(token), now() - timedelta(minutes=config("session_idle_minutes"))


def authenticate(token):
    session = one(_SESSION_REFRESH_SQL, _session_refresh_params(token))
    require(session, 401)
    return session["account_id"]


def student_query(statement, params=(), *, account=None, session_token=None):
    """Run a student read with a trusted account or an atomically refreshed bearer session."""
    if session_token is None:
        return query(f"""
            WITH request_account AS (SELECT %s::bigint AS account_id)
            SELECT result.* FROM ({statement}) AS result
        """, (account, *params))
    # A valid session can have no linked record or matching rows.
    rows = query(f"""
        WITH request_account AS ({_SESSION_REFRESH_SQL})
        SELECT data.* FROM request_account
        LEFT JOIN LATERAL (SELECT TRUE AS has_data, result.* FROM ({statement}) AS result) data ON TRUE
    """, (*_session_refresh_params(session_token), *params))
    require(rows, 401)
    return [row for row in rows if row.pop("has_data")]


def logout(token):
    if token:
        execute("DELETE FROM faheem_mvp.student_sessions WHERE digest=%s", (digest(token),))


def profile(account, *, session_token=None):
    rows = student_query("""
        SELECT id,display_name,phone,created_at FROM faheem_mvp.student_accounts
        WHERE id=(SELECT account_id FROM request_account)
    """, account=account, session_token=session_token)
    return rows[0] if rows else None


@transaction.atomic
def bind(telegram_id, token):
    require(TOKEN.fullmatch(token), 422)
    pending = one("SELECT account_id FROM faheem_mvp.identity_challenges WHERE digest=%s AND kind='bind'", (digest(token),))
    require(pending, 422)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (pending["account_id"],))
    row = _consume("bind", token)
    account = row["account_id"]
    require(insert("telegram_bindings", {"account_id": account, "telegram_id": telegram_id}, ignore=True), 409)
    audit("telegram_bound", account, account)


def telegram_account(telegram_id):
    result = one("SELECT account_id FROM faheem_mvp.telegram_bindings WHERE telegram_id=%s", (telegram_id,))
    return result["account_id"] if result else None


def bound_telegram(account):
    return one("SELECT telegram_id FROM faheem_mvp.telegram_bindings WHERE account_id=%s", (account,))


@transaction.atomic
def unbind_telegram(account, password):
    student = one("SELECT password_hash FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    require(student and _valid_password(password, student["password_hash"]), 401)
    execute("DELETE FROM faheem_mvp.telegram_bindings WHERE account_id=%s", (account,))
    execute("""
        UPDATE faheem_mvp.identity_challenges SET consumed_at=now()
        WHERE account_id=%s AND kind IN ('bind','reset') AND consumed_at IS NULL
    """, (account,))
    audit("telegram_binding_revoked", account, account)


def queue_recovery(phone, *, requested_telegram_id=None):
    phone = phone_number(phone)
    rate_limit(f"password-recovery:{phone}", 3)
    insert("password_reset_requests", {"id": uuid4(), "encrypted_phone": seal(phone.encode()),
                                       "requested_telegram_id": requested_telegram_id})


def queue_telegram_recovery(telegram_id):
    row = one("""
        SELECT a.phone FROM faheem_mvp.student_accounts a JOIN faheem_mvp.telegram_bindings t ON t.account_id=a.id
        WHERE t.telegram_id=%s
    """, (telegram_id,))
    if row:
        queue_recovery(row["phone"], requested_telegram_id=telegram_id)


def _prepare_reset_delivery(request):
    challenge_ttl = timedelta(minutes=config("challenge_ttl_minutes"))
    if not request["encrypted_phone"] or request["requested_at"] < now() - challenge_ttl:
        return None
    try:
        phone = unseal(request["encrypted_phone"]).decode()
    except (InvalidToken, ValueError):
        return None
    account = one("SELECT id,created_at FROM faheem_mvp.student_accounts WHERE phone=%s FOR UPDATE", (phone,))
    if not account or account["created_at"] > request["requested_at"]:
        return None
    account_id = account["id"]
    if one("""
        SELECT 1 FROM faheem_mvp.security_audit WHERE actor_id=%s AND subject_ref=%s
        AND action IN ('password_reset','password_changed','lost_chat_recovered') AND created_at>=%s LIMIT 1
    """, (account_id, str(account_id), request["requested_at"])):
        return None
    binding = bound_telegram(account_id)
    if not binding or request["requested_telegram_id"] not in (None, binding["telegram_id"]):
        return None
    cutoff = now() - timedelta(seconds=config("reset_cooldown_seconds"))
    if one("""
        SELECT 1 FROM faheem_mvp.password_reset_deliveries
        WHERE account_id=%s AND (state='sending' OR created_at>%s)
    """, (account_id, cutoff)):
        return None
    if request["requested_telegram_id"] is None and one("""
        SELECT 1 FROM faheem_mvp.password_reset_deliveries d
        JOIN faheem_mvp.identity_challenges c ON c.digest=d.challenge_digest
        WHERE d.account_id=%s AND d.telegram_id=%s AND d.state IN ('sent','unknown')
          AND c.consumed_at IS NULL AND c.expires_at>now()
    """, (account_id, binding["telegram_id"])):
        return None
    # Cover codes issued shortly before upgrading to the delivery ledger.
    if one("""
        SELECT 1 FROM faheem_mvp.identity_challenges WHERE account_id=%s AND kind='reset' AND consumed_at IS NULL
        AND expires_at>%s AND NOT EXISTS (SELECT 1 FROM faheem_mvp.password_reset_deliveries WHERE account_id=%s)
    """, (account_id, cutoff + challenge_ttl, account_id)):
        return None
    execute("""
        UPDATE faheem_mvp.identity_challenges SET consumed_at=now()
        WHERE account_id=%s AND kind='reset' AND consumed_at IS NULL
    """, (account_id,))
    code = challenge("reset", account_id)
    delivery = {"request_id": request["id"], "account_id": account_id, "telegram_id": binding["telegram_id"],
                "challenge_digest": digest(code), "state": "sending"}
    insert("password_reset_deliveries", delivery)
    return delivery, code


def _reset_delivery_is_current(delivery):
    return not recovery_held() and one("""
        SELECT 1 FROM faheem_mvp.password_reset_deliveries d
        JOIN faheem_mvp.telegram_bindings b ON b.account_id=d.account_id AND b.telegram_id=d.telegram_id
        JOIN faheem_mvp.identity_challenges c ON c.digest=d.challenge_digest
        WHERE d.request_id=%s AND d.state='sending' AND c.consumed_at IS NULL AND c.expires_at>now()
    """, (delivery["request_id"],))


@transaction.atomic
def _settle_reset_delivery(delivery, state):
    changed = execute("""
        UPDATE faheem_mvp.password_reset_deliveries SET state=%s,updated_at=now()
        WHERE request_id=%s AND state='sending'
    """, (state, delivery["request_id"]))
    if changed and state == "failed":
        execute("UPDATE faheem_mvp.identity_challenges SET consumed_at=now() WHERE digest=%s AND consumed_at IS NULL",
                (delivery["challenge_digest"],))


def dispatch_recovery(send):
    if recovery_held():
        return
    execute("""
        UPDATE faheem_mvp.password_reset_deliveries SET state='unknown',updated_at=now()
        WHERE state='sending' AND updated_at<now()-interval '2 minutes'
    """)
    for _ in range(20):
        if recovery_held():
            return
        with transaction.atomic():
            request = one("""
                SELECT * FROM faheem_mvp.password_reset_requests WHERE settled_at IS NULL
                ORDER BY requested_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            """)
            if not request:
                return
            execute("UPDATE faheem_mvp.password_reset_requests SET encrypted_phone=NULL, settled_at=now() WHERE id=%s",
                    (request["id"],))
            prepared = _prepare_reset_delivery(request)
        if not prepared:
            continue
        delivery, code = prepared
        state = "failed"
        if _reset_delivery_is_current(delivery):
            try:
                outcome = send(delivery["telegram_id"], f"رمز استعادة حساب فهيم · {code}")
            except Exception:
                outcome = "unknown"
            state = outcome if outcome in ("sent", "failed") else "unknown"
        _settle_reset_delivery(delivery, state)


def telegram_recovery_status(telegram_id):
    return one("""
        SELECT d.state,COALESCE(c.consumed_at IS NULL AND c.expires_at>now(),false) AS usable
        FROM faheem_mvp.telegram_bindings b
        JOIN faheem_mvp.password_reset_deliveries d ON d.account_id=b.account_id AND d.telegram_id=b.telegram_id
        LEFT JOIN faheem_mvp.identity_challenges c ON c.digest=d.challenge_digest
        WHERE b.telegram_id=%s ORDER BY d.created_at DESC,d.request_id DESC LIMIT 1
    """, (telegram_id,))


def _change_password(account, password_hash, action):
    execute("UPDATE faheem_mvp.student_accounts SET password_hash=%s WHERE id=%s", (password_hash, account))
    execute("DELETE FROM faheem_mvp.student_sessions WHERE account_id=%s", (account,))
    execute("UPDATE faheem_mvp.identity_challenges SET consumed_at=now() WHERE account_id=%s AND consumed_at IS NULL", (account,))
    audit(action, account, account)


@transaction.atomic
def reset_password(token, password):
    require(TOKEN.fullmatch(token), 422)
    pending = one("SELECT account_id FROM faheem_mvp.identity_challenges WHERE digest=%s AND kind='reset'", (digest(token),))
    require(pending, 422)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (pending["account_id"],))
    password_hash = _password(password)
    row = _consume("reset", token)
    _change_password(row["account_id"], password_hash, "password_reset")


@transaction.atomic
def change_password(account, current, password):
    password_hash = _password(password)
    row = one("SELECT password_hash FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    require(row and _valid_password(current, row["password_hash"]), 401)
    _change_password(account, password_hash, "password_changed")


def lost_chat_recovery_enabled():
    return is_policy_approved(config("lost_chat_recovery_approval")) and is_policy_approved(config("phone_verifier_approval"))


def begin_lost_chat_recovery(phone, verifier=None):
    """Issue a uniform phone-ownership challenge for lost-chat recovery without disclosing account existence."""
    require(lost_chat_recovery_enabled(), 503, "LOST_CHAT_RECOVERY_DISABLED")
    phone = phone_number(phone)
    rate_limit(f"lost-chat-recovery:{phone}", 3)
    verifier = verifier or ApprovedPhoneVerifier()
    with transaction.atomic():
        token = challenge("lost_chat", phone=phone)
        verifier.start(phone, token)
    return token


def complete_lost_chat_recovery(phone, token, proof, password, verifier=None):
    """Verify phone ownership via U04, revoke old Telegram binding and sessions, and reset credentials atomically."""
    require(lost_chat_recovery_enabled(), 503, "LOST_CHAT_RECOVERY_DISABLED")
    phone = phone_number(phone)
    require(TOKEN.fullmatch(token) and isinstance(proof, str) and 1 <= len(proof) <= 150 and proof.isprintable(), 422)
    password_hash = _password(password)
    token_digest = digest(token)
    pending = one("""
        SELECT 1 FROM faheem_mvp.identity_challenges
        WHERE digest=%s AND kind='lost_chat' AND phone=%s AND consumed_at IS NULL AND expires_at>now()
    """, (token_digest, phone))
    require(pending, 422)
    require(_reserve_phone_proof(token_digest, kind="lost_chat"), 429, "PHONE_PROOF_LIMIT_EXCEEDED")
    evidence = (verifier or ApprovedPhoneVerifier()).verify(phone, token, proof)
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    with transaction.atomic():
        row = one("""
            SELECT digest FROM faheem_mvp.identity_challenges
            WHERE digest=%s AND kind='lost_chat' AND phone=%s AND consumed_at IS NULL AND expires_at>now() FOR UPDATE
        """, (token_digest, phone))
        require(row, 422)
        execute("""
            UPDATE faheem_mvp.identity_challenges SET consumed_at=now(), encrypted_nonce=NULL, verified_evidence=NULL
            WHERE digest=%s
        """, (token_digest,))
        account = one("SELECT id FROM faheem_mvp.student_accounts WHERE phone=%s FOR UPDATE", (phone,))
        require(account, 422)
        account_id = account["id"]
        if execute("DELETE FROM faheem_mvp.telegram_bindings WHERE account_id=%s", (account_id,)):
            audit("telegram_binding_revoked", account_id, account_id, evidence)
        execute("UPDATE faheem_mvp.student_accounts SET password_hash=%s WHERE id=%s", (password_hash, account_id))
        execute("DELETE FROM faheem_mvp.student_sessions WHERE account_id=%s", (account_id,))
        execute("UPDATE faheem_mvp.identity_challenges SET consumed_at=now() WHERE account_id=%s AND consumed_at IS NULL",
                (account_id,))
        audit("lost_chat_recovered", account_id, account_id, evidence)


@transaction.atomic
def recover_lost_chat(actor, account_id, evidence):
    """Audited Admin lost-chat clearance: unbind Telegram, kill sessions, and issue one-time reset code."""
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    require(one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account_id,)), 404)
    if execute("DELETE FROM faheem_mvp.telegram_bindings WHERE account_id=%s", (account_id,)):
        audit("telegram_binding_revoked", actor, account_id, evidence)
    execute("DELETE FROM faheem_mvp.student_sessions WHERE account_id=%s", (account_id,))
    execute("""
        UPDATE faheem_mvp.identity_challenges SET consumed_at=now(), encrypted_nonce=NULL, verified_evidence=NULL
        WHERE account_id=%s AND consumed_at IS NULL
    """, (account_id,))
    token = challenge("reset", account_id)
    audit("lost_chat_recovery_issued", actor, account_id, evidence)
    return token


def _official_record(record, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return one("SELECT id FROM faheem_mvp.academic_records WHERE id=%s AND provenance='faculty' AND replaced_by IS NULL" + suffix, (record,))


def _normalize_university_id(university_id):
    if university_id is None:
        return None
    value = digits(university_id.strip())
    if not value:
        return None
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value), 422)
    return value


def claim_candidate_mode():
    if not (config("academic_claims") and is_policy_approved(config("claim_candidate_approval"))):
        return ""
    raw = config("claim_candidate_approval")
    if isinstance(raw, str) and raw.strip().lower() in {"exact_id", "exact_id_only"}:
        return "exact_id_only"
    return "name_or_id"


@transaction.atomic
def invite_claim(actor, account, record, evidence):
    require(config("academic_claims"), 503)
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    require(one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s", (account,)) and _official_record(record), 422)
    token = secrets.token_hex(32)
    insert("record_claim_invitations", {"digest": digest(token), "account_id": account, "record_id": record,
        "evidence_ref": evidence, "issued_by": actor, "expires_at": now() + timedelta(minutes=30)})
    audit("claim_invitation_issued", actor, account, evidence)
    return token


@transaction.atomic
def request_claim(account, code):
    require(config("academic_claims"), 503)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    hashed = digest(code)
    invitation = one("""
        SELECT record_id FROM faheem_mvp.record_claim_invitations WHERE digest=%s AND account_id=%s
        AND expires_at>now() AND consumed_at IS NULL FOR UPDATE
    """, (hashed, account))
    require(invitation and _official_record(invitation["record_id"]), 422)
    claim = _pending_claim(account, invitation["record_id"], match_basis="invitation", match_count=1)
    execute("UPDATE faheem_mvp.record_claim_invitations SET consumed_at=now() WHERE digest=%s", (hashed,))
    return claim


def _pending_claim(account, record, *, match_basis="invitation", match_count=1):
    claim = insert("record_claims", {
        "id": uuid4(), "account_id": account, "record_id": record,
        "match_basis": match_basis, "match_count": max(1, int(match_count)),
    }, ignore=True, returning="id")
    require(claim, 409, "CLAIM_ALREADY_PENDING")
    return claim


def _candidate_search_allowed(account):
    require(claim_candidate_mode(), 503)
    require(not one("""
        SELECT 1 FROM faheem_mvp.academic_account_links l JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
        WHERE l.account_id=%s AND l.ended_at IS NULL AND r.provenance='faculty'
    """, (account,)), 409)


def candidate_limit():
    return max(1, min(50, config("claim_candidate_limit")))


class CandidateList(list):
    def __init__(self, items=(), *, limit=15, truncated=False):
        super().__init__(items)
        self.limit = limit
        self.truncated = truncated


def _search_candidate_rows(display_name, year, university_id=None):
    university_id = _normalize_university_id(university_id)
    if claim_candidate_mode() == "exact_id_only":
        require(university_id is not None, 422, "UNIVERSITY_ID_REQUIRED")
    name = arabic_key(display_name)
    words = name.split()
    require(2 <= len(words) <= 10 and all(
        all(unicodedata.category(char)[0] in {"L", "M"} or char.isdigit() for char in word) for word in words
    ), 422)
    prefix = like_pattern(" ".join(words[:3])) + " %" if len(words) >= 3 else ""
    full_prefix = like_pattern(name) + " %" if len(words) >= 4 else ""
    first_last_exact = f"{words[0]} {words[-1]}" if university_id is not None else ""
    first_last_like = f"{like_pattern(words[0])} % {like_pattern(words[-1])}" if university_id is not None else ""
    limit = candidate_limit()
    rows = query("""
        SELECT r.id,r.official_name,y.label AS academic_year,d.name AS department,
               (r.normalized_name=%s) AS exact_name
        FROM faheem_mvp.academic_records r JOIN faheem_mvp.yearly_exam_identities i ON i.academic_record_id=r.id
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        LEFT JOIN faheem_mvp.departments d ON d.code=r.department_code
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL AND y.start_year=%s
          AND (
              r.normalized_name=%s
              OR (%s<>'' AND r.normalized_name LIKE %s)
              OR (%s<>'' AND (r.normalized_name=%s OR r.normalized_name LIKE %s))
          )
          AND (%s::text IS NULL OR lower(r.university_id)=lower(%s))
        ORDER BY CASE
            WHEN r.normalized_name=%s THEN 0
            WHEN (%s<>'' AND r.normalized_name LIKE %s) THEN 1
            WHEN (%s<>'' AND r.normalized_name LIKE %s) THEN 2
            ELSE 3
        END,r.normalized_name,r.id LIMIT %s
    """, (name, year, name, prefix, prefix, first_last_like, first_last_exact, first_last_like,
          university_id, university_id, name, full_prefix, full_prefix, prefix, prefix, limit + 1))
    return rows[:limit], len(rows) > limit


def _store_candidates(rows, *, account_id=None, challenge_digest=None, expires=None, university_id=None,
                      truncated=False, limit=15):
    expires = expires or (now() + timedelta(minutes=10))
    results = CandidateList(limit=limit, truncated=truncated)
    match_count = (len(rows) + (1 if truncated else 0)) if rows else 0
    for row in rows:
        exact_name = bool(row.pop("exact_name", False))
        if university_id:
            basis = "exact_id_and_name" if exact_name else "exact_id"
        else:
            basis = "exact_name" if exact_name else "prefix_name"
        token = secrets.token_hex(32)
        insert("claim_candidates", {
            "digest": digest(token),
            "account_id": account_id,
            "challenge_digest": challenge_digest,
            "record_id": row.pop("id"),
            "match_basis": basis,
            "match_count": match_count,
            "expires_at": expires,
        })
        results.append({**row, "candidate": token})
    return results


def claim_candidates(account, year, university_id=None):
    _candidate_search_allowed(account)
    rate_limit(f"claim-candidates:{account}", 5)
    university_id = _normalize_university_id(university_id)
    rows, truncated = _search_candidate_rows(profile(account)["display_name"], year, university_id)
    with transaction.atomic():
        results = _store_candidates(
            rows, account_id=account, university_id=university_id,
            truncated=truncated, limit=candidate_limit(),
        )
        audit("academic_candidates_previewed", account, year, "exact-id" if university_id else "name")
    return results


def preactivation_candidates(token, name, year, university_id=None, *, phone=None, proof=None,
                             verifier=None, telegram_onboarding=False):
    require(claim_candidate_mode(), 503)
    require(TOKEN.fullmatch(token), 422)
    require(len(name) <= 150 and 2 <= len(re.split("[ -]", name)) <= 10 and all(
        word and all(unicodedata.category(char)[0] in {"L", "M"} for char in word) for word in re.split("[ -]", name)
    ), 422)
    token_digest = digest(token)
    if telegram_onboarding:
        require(config("phone_verifier_approval"), 503)
        challenge_row = one("""
            SELECT digest, expires_at FROM faheem_mvp.identity_challenges
            WHERE digest=%s AND kind='phone' AND telegram_id IS NOT NULL AND verified_evidence IS NOT NULL
              AND consumed_at IS NULL AND expires_at>now()
        """, (token_digest,))
        require(challenge_row, 422)
    else:
        phone = phone_number(phone)
        _verify_challenge_proof(phone, token, proof, verifier=verifier)
        challenge_row = one("""
            SELECT digest, expires_at FROM faheem_mvp.identity_challenges
            WHERE digest=%s AND kind='phone' AND telegram_id IS NULL AND phone=%s
              AND consumed_at IS NULL AND expires_at>now()
        """, (token_digest, phone))
        require(challenge_row, 422)
    rate_limit(f"preactivation-candidates:{token_digest}", 5)
    university_id = _normalize_university_id(university_id)
    rows, truncated = _search_candidate_rows(name, year, university_id)
    expires = min(challenge_row["expires_at"], now() + timedelta(minutes=10))
    with transaction.atomic():
        results = _store_candidates(
            rows, challenge_digest=token_digest, expires=expires, university_id=university_id,
            truncated=truncated, limit=candidate_limit(),
        )
        audit("preactivation_candidates_previewed", None, year, "exact-id" if university_id else "name")
    return results


@transaction.atomic
def select_candidate(account, token):
    require(TOKEN.fullmatch(token), 422)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    _candidate_search_allowed(account)
    hashed = digest(token)
    row = one("""
        SELECT record_id,match_basis,match_count FROM faheem_mvp.claim_candidates WHERE digest=%s AND account_id=%s
        AND expires_at>now() AND consumed_at IS NULL FOR UPDATE
    """, (hashed, account))
    require(row and _official_record(row["record_id"]), 422)
    claim = _pending_claim(account, row["record_id"], match_basis=row["match_basis"], match_count=row["match_count"])
    execute("UPDATE faheem_mvp.claim_candidates SET consumed_at=now() WHERE digest=%s", (hashed,))
    audit("academic_candidate_claim_requested", account, claim)
    return claim


def claim_status(account):
    """Return safe non-PII status for an account's academic link and active pending claim."""
    require(config("academic_claims"), 503)
    link = one("""
        SELECT r.provenance,r.official_name,d.name AS department
        FROM faheem_mvp.academic_account_links l
        JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
        LEFT JOIN faheem_mvp.departments d ON d.code=r.department_code
        WHERE l.account_id=%s AND l.ended_at IS NULL
    """, (account,))
    pending = one("""
        SELECT id,state,match_basis,match_count,created_at
        FROM faheem_mvp.record_claims WHERE account_id=%s AND state='pending'
    """, (account,))
    mode = claim_candidate_mode() or "disabled"
    return {
        "candidate_mode": mode,
        "exact_id_required": mode == "exact_id_only",
        "linked_provenance": link["provenance"] if link else None,
        "linked_record": {"official_name": link["official_name"], "department": link["department"]} if link else None,
        "pending_claim": pending,
    }


@transaction.atomic
def provisional_record(account, name):
    require(config("academic_claims"), 503)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    require(not one("SELECT 1 FROM faheem_mvp.academic_account_links WHERE account_id=%s AND ended_at IS NULL", (account,)), 409)
    return _insert_provisional_record(account, name)


def _replace_active_link(actor, account, record, evidence):
    """End any prior active link, mark replaced provisional records, and insert the new official link."""
    prior = one("SELECT id, academic_record_id FROM faheem_mvp.academic_account_links WHERE account_id=%s AND ended_at IS NULL",
                (account,))
    if prior and prior["academic_record_id"] != record:
        execute("UPDATE faheem_mvp.academic_records SET replaced_by=%s WHERE id=%s AND provenance='user_submitted'",
                (record, prior["academic_record_id"]))
        execute("UPDATE faheem_mvp.academic_account_links SET ended_at=now() WHERE id=%s", (prior["id"],))
        audit("academic_link_replaced", actor, f"{account}:{prior['academic_record_id']}->{record}", evidence)
    if not prior or prior["academic_record_id"] != record:
        insert("academic_account_links", {"account_id": account, "academic_record_id": record, "evidence_ref": evidence})
    return prior


@transaction.atomic
def approve_claim(claim_id, actor, evidence):
    require(config("academic_claims"), 503)
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    claim = one("SELECT * FROM faheem_mvp.record_claims WHERE id=%s AND state='pending' FOR UPDATE", (claim_id,))
    require(claim and _official_record(claim["record_id"], lock=True), 409)
    account, record = claim["account_id"], claim["record_id"]
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    _replace_active_link(actor, account, record, evidence)
    execute("UPDATE faheem_mvp.record_claims SET state='approved' WHERE id=%s", (claim_id,))
    audit("academic_claim_approved", actor, claim_id, evidence)


@transaction.atomic
def reject_claim(claim_id, actor, evidence):
    """Reject a pending claim with atomic audit so the account is free to submit another."""
    require(config("academic_claims"), 503)
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    claim = one("SELECT id FROM faheem_mvp.record_claims WHERE id=%s AND state='pending' FOR UPDATE", (claim_id,))
    require(claim, 409)
    execute("UPDATE faheem_mvp.record_claims SET state='rejected' WHERE id=%s", (claim_id,))
    audit("academic_claim_rejected", actor, claim_id, evidence)


@transaction.atomic
def relink_account(actor, account, record, evidence):
    """Replace an account's active official or provisional link with atomic audit."""
    require(config("academic_claims"), 503)
    require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422)
    require(one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,)), 404)
    require(_official_record(record, lock=True), 409)
    prior = _replace_active_link(actor, account, record, evidence)
    require(not prior or prior["academic_record_id"] != record, 409, "ALREADY_LINKED_TO_RECORD")
    execute("UPDATE faheem_mvp.record_claims SET state='rejected' WHERE account_id=%s AND state='pending'", (account,))
    if not prior:
        audit("academic_link_assigned", actor, f"{account}:{record}", evidence)


def review_claim(actor, claim_id):
    """Return a phone-free U05 dossier for supervised Admin review of a record claim."""
    claim = one("""
        SELECT c.id,c.account_id,c.record_id,c.state,c.created_at,c.match_basis,c.match_count,
               a.display_name,
               cur_r.id AS current_record_id,cur_r.provenance AS current_provenance,cur_r.official_name AS current_official_name,
               target.official_name AS target_official_name,target.university_id AS target_university_id,
               d.name AS target_department,
               (SELECT count(*) FROM faheem_mvp.academic_account_links l2
                WHERE l2.academic_record_id=target.id AND l2.ended_at IS NULL) AS active_linked_accounts,
               (SELECT count(*) FROM faheem_mvp.academic_records r2
                WHERE r2.provenance='faculty' AND r2.replaced_by IS NULL AND r2.normalized_name=target.normalized_name) AS same_name_official_count
        FROM faheem_mvp.record_claims c
        JOIN faheem_mvp.student_accounts a ON a.id=c.account_id
        JOIN faheem_mvp.academic_records target ON target.id=c.record_id
        LEFT JOIN faheem_mvp.departments d ON d.code=target.department_code
        LEFT JOIN faheem_mvp.academic_account_links cur_l ON cur_l.account_id=c.account_id AND cur_l.ended_at IS NULL
        LEFT JOIN faheem_mvp.academic_records cur_r ON cur_r.id=cur_l.academic_record_id
        WHERE c.id=%s
    """, (claim_id,))
    require(claim, 404)
    identities = query("""
        SELECT y.label AS academic_year,i.exam_number
        FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        WHERE i.academic_record_id=%s ORDER BY y.start_year DESC,i.exam_number
    """, (claim["record_id"],))
    audit("academic_claim_reviewed", actor, claim_id)
    return {
        "id": claim["id"],
        "state": claim["state"],
        "created_at": claim["created_at"],
        "match_basis": claim["match_basis"],
        "match_count": claim["match_count"],
        "ambiguous_match": claim["match_count"] > 1 or claim["same_name_official_count"] > 1,
        "account": {
            "id": claim["account_id"],
            "display_name": claim["display_name"],
            "current_link": {
                "record_id": claim["current_record_id"],
                "provenance": claim["current_provenance"],
                "official_name": claim["current_official_name"],
            } if claim["current_record_id"] is not None else None,
        },
        "target_record": {
            "id": claim["record_id"],
            "official_name": claim["target_official_name"],
            "university_id": claim["target_university_id"],
            "department": claim["target_department"],
            "active_linked_accounts": claim["active_linked_accounts"],
            "same_name_official_count": claim["same_name_official_count"],
            "yearly_exam_identities": identities,
        },
    }


def provisional_queue(after=0, limit=16):
    """Return a redacted paginated queue of active user-submitted provisional records."""
    return query("""
        SELECT l.account_id,r.id AS record_id,r.created_at,
               (SELECT c.id FROM faheem_mvp.record_claims c WHERE c.account_id=l.account_id AND c.state='pending' LIMIT 1) AS pending_claim,
               (SELECT count(*) FROM faheem_mvp.academic_records f
                WHERE f.provenance='faculty' AND f.replaced_by IS NULL AND f.normalized_name=r.normalized_name) AS matching_faculty_count
        FROM faheem_mvp.academic_account_links l
        JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
        WHERE l.ended_at IS NULL AND r.provenance='user_submitted' AND r.replaced_by IS NULL AND r.id>%s
        ORDER BY r.id LIMIT %s
    """, (after, limit))


def review_provisional(actor, account_id):
    """Inspect a student's active provisional record and candidate official faculty matches without PII."""
    row = one("""
        SELECT l.account_id,a.display_name,r.id AS provisional_record_id,r.official_name,r.normalized_name,r.created_at,
               (SELECT c.id FROM faheem_mvp.record_claims c WHERE c.account_id=l.account_id AND c.state='pending' LIMIT 1) AS pending_claim
        FROM faheem_mvp.academic_account_links l
        JOIN faheem_mvp.student_accounts a ON a.id=l.account_id
        JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
        WHERE l.account_id=%s AND l.ended_at IS NULL AND r.provenance='user_submitted' AND r.replaced_by IS NULL
    """, (account_id,))
    require(row, 404)
    words = row["normalized_name"].split()
    prefix = like_pattern(" ".join(words[:3])) + " %" if len(words) >= 3 else ""
    matches = query("""
        SELECT r.id AS record_id,r.official_name,r.university_id,d.name AS department,
               max(y.label) AS latest_academic_year
        FROM faheem_mvp.academic_records r
        LEFT JOIN faheem_mvp.departments d ON d.code=r.department_code
        LEFT JOIN faheem_mvp.yearly_exam_identities i ON i.academic_record_id=r.id
        LEFT JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
          AND (r.normalized_name=%s OR (%s<>'' AND r.normalized_name LIKE %s))
        GROUP BY r.id,r.official_name,r.university_id,d.name,r.normalized_name
        ORDER BY (r.normalized_name=%s) DESC,r.normalized_name,r.id LIMIT 15
    """, (row["normalized_name"], prefix, prefix, row["normalized_name"]))
    audit("provisional_record_reviewed", actor, account_id)
    return {
        "account_id": row["account_id"],
        "display_name": row["display_name"],
        "provisional_record_id": row["provisional_record_id"],
        "official_name": row["official_name"],
        "created_at": row["created_at"],
        "pending_claim": row["pending_claim"],
        "matching_faculty_candidates": matches,
    }
