import re
from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.utils.timezone import now

from .identity import EVIDENCE, audit
from .support import config, execute, insert, json_value, one, query, require


SCOPES = {"operations", "publication", "policy", "identity", "content", "alerts"}


def admin_inventory():
    """Return all registered Telegram admins, recovery approvers, and open recovery requests."""
    return {
        "admins": query(
            "SELECT telegram_id, role, scopes, active, created_at FROM faheem_mvp.telegram_admins ORDER BY created_at, telegram_id"
        ),
        "recovery_approvers": query(
            "SELECT telegram_id, evidence_ref, active, qualified_at FROM faheem_mvp.recovery_approvers ORDER BY qualified_at, telegram_id"
        ),
        "pending_recoveries": query(
            "SELECT id, old_telegram_id, new_telegram_id, evidence_ref, expires_at FROM faheem_mvp.admin_recoveries "
            "WHERE applied_at IS NULL AND expires_at>now() ORDER BY expires_at"
        ),
    }


def admin_role(actor):
    return one("SELECT role,scopes FROM faheem_mvp.telegram_admins WHERE telegram_id=%s AND active", (actor,))


def allows(actor, scope):
    admin = admin_role(actor)
    return bool(admin and (admin["role"] == "super_admin" or scope in admin["scopes"]))


@transaction.atomic
def bootstrap_admin(actor, evidence):
    require(config("admin_bootstrap") and actor > 0 and EVIDENCE.fullmatch(evidence), 403)
    execute("LOCK TABLE faheem_mvp.telegram_admins IN EXCLUSIVE MODE")
    require(not one("SELECT 1 FROM faheem_mvp.telegram_admins LIMIT 1"), 409)
    insert("telegram_admins", {"telegram_id": actor, "role": "super_admin", "scopes": json_value([])})
    audit("super_admin_bootstrapped", None, actor, evidence)


@transaction.atomic
def bootstrap_owners(entries, *, dry_run=False):
    """Atomically bootstrap one or more initial super_admin co-owners (and optional admins) from a validated list."""
    require(config("admin_bootstrap"), 403)
    require(isinstance(entries, list) and 1 <= len(entries) <= 10, 422, "INVALID_OWNERS_MANIFEST")
    normalized = []
    seen = set()
    super_count = 0
    for item in entries:
        require(isinstance(item, dict), 422, "INVALID_OWNERS_MANIFEST")
        tid = item.get("telegram_id")
        role = item.get("role", "super_admin")
        evidence = item.get("evidence_ref", "")
        scopes = item.get("scopes", [])
        require(
            isinstance(tid, int) and not isinstance(tid, bool) and tid > 0 and tid not in seen,
            422,
            "INVALID_OWNER_TELEGRAM_ID",
        )
        require(role in {"super_admin", "admin"}, 422, "INVALID_OWNER_ROLE")
        require(isinstance(evidence, str) and EVIDENCE.fullmatch(evidence), 422, "INVALID_OWNER_EVIDENCE")
        if role == "super_admin":
            require(scopes == [] or scopes is None, 422, "INVALID_OWNER_SCOPES")
            clean_scopes = []
            super_count += 1
        else:
            require(isinstance(scopes, list) and scopes and set(scopes) <= SCOPES, 422, "INVALID_OWNER_SCOPES")
            clean_scopes = list(dict.fromkeys(scopes))
        seen.add(tid)
        normalized.append({"telegram_id": tid, "role": role, "scopes": clean_scopes, "evidence_ref": evidence})
    require(super_count >= 1, 422, "SUPER_ADMIN_REQUIRED")
    execute("LOCK TABLE faheem_mvp.telegram_admins IN EXCLUSIVE MODE")
    require(not one("SELECT 1 FROM faheem_mvp.telegram_admins LIMIT 1"), 409)
    for row in normalized:
        insert("telegram_admins", {"telegram_id": row["telegram_id"], "role": row["role"], "scopes": json_value(row["scopes"])})
        action = "super_admin_bootstrapped" if row["role"] == "super_admin" else "admin_permissions_changed"
        audit(action, None, row["telegram_id"], row["evidence_ref"])
    if dry_run:
        transaction.set_rollback(True)
    return {
        "dry_run": dry_run,
        "super_admins": [r["telegram_id"] for r in normalized if r["role"] == "super_admin"],
        "admins": [r["telegram_id"] for r in normalized if r["role"] == "admin"],
    }


@transaction.atomic
def set_admin(actor, target, scopes):
    authority = one("SELECT role,active FROM faheem_mvp.telegram_admins WHERE telegram_id=%s FOR UPDATE", (actor,))
    require(authority and authority["role"] == "super_admin" and authority["active"], 403)
    require(target > 0 and set(scopes) <= SCOPES, 422)
    existing = one("SELECT role FROM faheem_mvp.telegram_admins WHERE telegram_id=%s FOR UPDATE", (target,))
    require(not existing or existing["role"] != "super_admin", 403)
    execute("""
        INSERT INTO faheem_mvp.telegram_admins (telegram_id,role,scopes,active) VALUES (%s,'admin',%s,%s)
        ON CONFLICT (telegram_id) DO UPDATE SET role='admin',scopes=excluded.scopes,active=excluded.active
        WHERE telegram_admins.role<>'super_admin'
    """, (target, json_value(list(dict.fromkeys(scopes))), bool(scopes)))
    execute("DELETE FROM faheem_mvp.telegram_callbacks WHERE telegram_id=%s AND consumed_at IS NULL", (target,))
    audit("admin_permissions_changed", actor, target)


@transaction.atomic
def set_recovery_approver(actor, target, enabled, evidence):
    admin = admin_role(actor)
    require(admin and admin["role"] == "super_admin" and target != actor and EVIDENCE.fullmatch(evidence), 403)
    execute("""
        INSERT INTO faheem_mvp.recovery_approvers (telegram_id,evidence_ref,active,qualified_at) VALUES (%s,%s,%s,now())
        ON CONFLICT (telegram_id) DO UPDATE SET evidence_ref=excluded.evidence_ref,active=excluded.active,
          qualified_at=CASE WHEN recovery_approvers.active<>excluded.active THEN now() ELSE recovery_approvers.qualified_at END
    """, (target, evidence, enabled))
    if not enabled:
        execute("DELETE FROM faheem_mvp.telegram_callbacks WHERE telegram_id=%s AND consumed_at IS NULL", (target,))
    audit("recovery_approver_enrolled" if enabled else "recovery_approver_revoked", actor, target, evidence)


@transaction.atomic
def start_recovery(actor, old, replacement, evidence):
    require(actor not in (old, replacement) and old != replacement and EVIDENCE.fullmatch(evidence), 403)
    require(one("SELECT 1 FROM faheem_mvp.recovery_approvers WHERE telegram_id=%s AND active", (actor,)), 403)
    require(one("""
        SELECT 1 FROM faheem_mvp.telegram_admins WHERE telegram_id=%s AND role='super_admin' AND active FOR UPDATE
    """, (old,)), 409)
    require(not one("""
        SELECT 1 FROM faheem_mvp.admin_recoveries WHERE old_telegram_id=%s AND applied_at IS NULL AND expires_at>now()
    """, (old,)), 409, "RECOVERY_ALREADY_PENDING")
    require(not one("SELECT 1 FROM faheem_mvp.telegram_admins WHERE telegram_id=%s AND role='super_admin' AND active",
                    (replacement,)), 409)
    require(one("""
        SELECT 1 FROM faheem_mvp.recovery_approvers WHERE telegram_id NOT IN (%s,%s,%s) AND active
    """, (actor, old, replacement)), 409, "SECOND_RECOVERY_APPROVER_UNAVAILABLE")
    request = insert("admin_recoveries", {"id": uuid4(), "old_telegram_id": old, "new_telegram_id": replacement,
                     "evidence_ref": evidence, "expires_at": now() + timedelta(minutes=30)}, returning="id")
    audit("super_admin_recovery_requested", actor, request, evidence)
    return request


@transaction.atomic
def approve_recovery(actor, recovery_id):
    recovery = one("SELECT * FROM faheem_mvp.admin_recoveries WHERE id=%s AND expires_at>now() FOR UPDATE", (recovery_id,))
    require(recovery and actor not in (recovery["old_telegram_id"], recovery["new_telegram_id"]), 403)
    require(one("SELECT 1 FROM faheem_mvp.recovery_approvers WHERE telegram_id=%s AND active", (actor,)), 403)
    if recovery["applied_at"]:
        return "applied"
    if execute("""
        INSERT INTO faheem_mvp.admin_recovery_approvals (recovery_id,approver_id) VALUES (%s,%s)
        ON CONFLICT (recovery_id,approver_id) DO UPDATE SET approved_at=now()
        WHERE admin_recovery_approvals.approved_at<(SELECT qualified_at FROM faheem_mvp.recovery_approvers WHERE telegram_id=%s)
    """, (recovery_id, actor, actor)):
        audit("admin_recovery_approved", actor, recovery_id)
    approvals = one("""
        SELECT count(*) AS total FROM faheem_mvp.admin_recovery_approvals p JOIN faheem_mvp.recovery_approvers a ON a.telegram_id=p.approver_id
        WHERE p.recovery_id=%s AND a.active AND p.approved_at>=a.qualified_at
    """, (recovery_id,))["total"]
    if approvals < 2:
        return "waiting"
    require(execute("""
        UPDATE faheem_mvp.telegram_admins SET active=false WHERE telegram_id=%s AND role='super_admin' AND active
    """, (recovery["old_telegram_id"],)) == 1, 409)
    execute("""
        INSERT INTO faheem_mvp.telegram_admins (telegram_id,role,scopes,active) VALUES (%s,'super_admin','[]',true)
        ON CONFLICT (telegram_id) DO UPDATE SET role='super_admin',scopes='[]',active=true
    """, (recovery["new_telegram_id"],))
    execute("UPDATE faheem_mvp.admin_recoveries SET applied_at=now() WHERE id=%s", (recovery_id,))
    execute("DELETE FROM faheem_mvp.telegram_callbacks WHERE telegram_id=%s AND consumed_at IS NULL",
            (recovery["old_telegram_id"],))
    execute("""
        DELETE FROM faheem_mvp.student_sessions s USING faheem_mvp.telegram_bindings b
        WHERE b.account_id=s.account_id AND b.telegram_id=%s
    """, (recovery["old_telegram_id"],))
    audit("admin_recovery_applied", actor, recovery_id, recovery["evidence_ref"])
    return "applied"


@transaction.atomic
def set_operation_paused(actor, operation, paused, reason):
    require(allows(actor, "operations") and re.fullmatch(r"[A-Z_]{3,60}", reason), 403)
    job = one("SELECT attempt,state FROM faheem_mvp.processing_jobs WHERE id=%s FOR UPDATE", (operation,))
    allowed = {"queued", "running", "waiting_source"} if paused else {"paused"}
    require(job and job["state"] in allowed, 409)
    target = "paused" if paused else "queued"
    execute("""
        UPDATE faheem_mvp.processing_attempts SET state=%s,terminal_at=now()
        WHERE job_id=%s AND attempt=%s AND terminal_at IS NULL
    """, ("paused" if paused else "interrupted", operation, job["attempt"]))
    execute("""
        UPDATE faheem_mvp.processing_jobs SET state=%s,attempt=attempt+1,sequence=0,lease_until=NULL,next_attempt_at=NULL,updated_at=now()
        WHERE id=%s
    """, (target, operation))
    insert("processing_attempts", {"job_id": operation, "attempt": job["attempt"] + 1, "state": target})
    audit("pause" if paused else "resume", actor, operation, reason)
