import hashlib
import hmac
import logging
from bisect import bisect_right
from collections import Counter
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now
import httpx
from google.auth.exceptions import GoogleAuthError
from redis import Redis, RedisError

from .academic import EVALUATION_BATCH_SIZE, refresh_evaluations
from .admin_access import allows
from .drive import DriveError, GoogleDrive, active_scan, scan_root
from .identity import EVIDENCE, audit
from .ingestion import IMPORT_AGING_LIMIT, artifact_path, prepare_marks
from .content import expire_guides, queue_teaching
from .publication import emit, source_priority
from .support import Rejected, config, encoded, execute, insert, iter_rows, one, private_path, query, recovery_held, require
from .telemetry import request_latency


LOG = logging.getLogger(__name__)
_EVALUATION = {"MarksPublicationCommitted", "AcademicPolicyActivated", "AcademicPolicyRolledBack",
               "PromotionLimitOverrideChanged", "AcademicCurriculumUpdated",
               "AcademicDepartmentAssigned", "YearEndEvidenceUpdated",
               "CarriedCourseOverrideChanged", "AssessmentEnrollmentUpdated", "OfficialIdentityReconciled"}
_EVALUATION_BATCH_SIZE = EVALUATION_BATCH_SIZE
_RECOVERY_ACTIONS = (
    "official_identity_merged", "official_identity_year_reassigned", "official_identity_overlap_reconciled",
    "official_identity_intent_staged", "official_identity_created_in_publication",
    "drive_root_disabled", "material_withdrawn", "course_resource_withdrawn", "study_tip_withdrawn",
    "guide_assessment_source_revoked",
)
_ALERTS = {
    "ZERO_RELIABLE_ROWS": "معالجة تصحيح بلا علامات موثوقة",
    "STUDENT_REGISTERED": "تسجيل حساب طالب",
    "PROCESSING_DELAYED": "تأخّر معالجة ملف العلامات",
    "PROCESSING_BLOCKED": "توقفت معالجة ملف العلامات للمراجعة",
    "DRIVE_SCAN_DELAYED": "تعذّرت مزامنة أحد المصادر",
    "MANAGED_COPY_UNAVAILABLE": "نسخة مدارة غير متاحة",
    "CONTRIBUTION_READY": "مساهمة طلابية تنتظر المراجعة",
    "STUDY_TIP_READY": "نصيحة دراسية تنتظر المراجعة",
    "MATERIAL_REPORT_READY": "بلاغ عن مادة تعليمية ينتظر المراجعة",
    "DRIVE_POLL_STALE": "تجاوز مصدر مفعّل مهلة المزامنة",
    "DERIVED_STATE_STALE": "تأخر تحديث الملخصات الأكاديمية",
    "OUTBOX_BACKLOG": "تأخر تسليم العمليات الداخلية",
    "OUTBOX_BLOCKED": "توجد عمليات داخلية متوقفة للمراجعة",
    "QUEUE_UNAVAILABLE": "طابور المعالجة غير متاح",
}


def queue_connection():
    return Redis.from_url(settings.MVP_REDIS_URL, decode_responses=True, socket_connect_timeout=3, socket_timeout=8)


def queue_key(kind):
    return f"{settings.MVP_REDIS_PREFIX}:{kind}"


_ENQUEUE = """
if redis.call('LPOS', KEYS[1], ARGV[1]) then
    return 0
end
redis.call('LPUSH', KEYS[1], ARGV[1])
return 1
"""


def enqueue(queue, kind, item):
    return queue.eval(_ENQUEUE, 1, queue_key(kind), item)


@contextmanager
def _operational_lock(key):
    lock = one("SELECT pg_try_advisory_lock(704842,%s) AS acquired", (key,))["acquired"]
    try:
        yield lock
    finally:
        if lock:
            one("SELECT pg_advisory_unlock(704842,%s)", (key,))


@transaction.atomic
def request_rescan(actor, root_id, evidence):
    require(allows(actor, "operations") and EVIDENCE.fullmatch(evidence), 403)
    root = one("SELECT * FROM faheem_mvp.faculty_roots WHERE id=%s AND active FOR UPDATE", (root_id,))
    teaching_ok = config("content_publication") and config("teaching_sync_mode") in {"polling", "polling_and_rescan"}
    require(root and (config("official_ingestion") if root["scope_id"] else teaching_ok), 404)
    previous = one("SELECT id FROM faheem_mvp.drive_rescan_requests WHERE root_id=%s AND completed_at IS NULL", (root_id,))
    if previous:
        return previous["id"]
    request = insert("drive_rescan_requests", {"id": uuid4(), "root_id": root_id,
                     "requested_by": actor, "evidence_ref": evidence}, returning="id")
    audit("scoped_drive_rescan_requested", actor, request, evidence)
    return request


@transaction.atomic
def set_root_active(actor, root_id, state, evidence):
    require(allows(actor, "publication") and EVIDENCE.fullmatch(evidence), 403)
    require(state in {"enable", "disable"}, 422)
    root = one("SELECT scope_id FROM faheem_mvp.faculty_roots WHERE id=%s", (root_id,))
    require(root, 404)
    one("SELECT id FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (root["scope_id"],))
    enabled = state == "enable"
    if enabled and root["scope_id"]:
        require(one("""
            SELECT 1 FROM faheem_mvp.faculty_roots r JOIN faheem_mvp.parser_profile_scopes p
            ON p.scope_id=r.scope_id AND p.profile_id=r.parser_profile_id WHERE r.id=%s
        """, (root_id,)), 422, "PARSER_PROFILE_UNAPPROVED")
    if execute("UPDATE faheem_mvp.faculty_roots SET active=%s WHERE id=%s AND active<>%s", (enabled, root_id, enabled)):
        if not enabled:
            execute("UPDATE faheem_mvp.drive_scan_runs SET state='cancelled' WHERE root_id=%s AND state='running'", (root_id,))
            execute("UPDATE faheem_mvp.drive_rescan_requests SET completed_at=now() WHERE root_id=%s AND completed_at IS NULL",
                    (root_id,))
            for material in query("""
                SELECT m.id FROM faheem_mvp.educational_materials m
                JOIN faheem_mvp.source_revisions r ON r.id=m.source_revision_id
                JOIN faheem_mvp.drive_files f ON f.id=r.file_id
                WHERE f.root_id=%s AND m.withdrawn_at IS NULL
            """, (root_id,)):
                execute("UPDATE faheem_mvp.guide_requests SET state='unavailable',result=NULL,plan=NULL WHERE source_ids @> %s",
                        (json_value([str(material["id"])]),))
        audit("drive_root_activated" if enabled else "drive_root_disabled", actor, root_id, evidence)
        return True
    return False


def _scan_route(drive, root, *, page_limit=20, reconcile_limit=100):
    run = active_scan(root["id"])
    if not run:
        return False
    requested = execute("""
        UPDATE faheem_mvp.drive_rescan_requests SET scan_id=%s
        WHERE root_id=%s AND completed_at IS NULL AND scan_id IS NULL
    """, (run["id"], root["id"]))
    if not requested and run["next_attempt_at"] and run["next_attempt_at"] > now():
        return False
    try:
        scan_root(drive, root, queue_teaching, run, page_limit=page_limit, reconcile_limit=reconcile_limit)
    except Exception as error:
        count = run["failure_count"] + 1
        code = str(error) if isinstance(error, DriveError) else "DRIVE_SCAN_FAILED"
        execute("""
            UPDATE faheem_mvp.drive_scan_runs SET failure_count=%s,error_code=%s,next_attempt_at=%s WHERE id=%s
        """, (count, code, now() + timedelta(seconds=min(900, 30 * 2 ** min(5, count - 1))), run["id"]))
        if count == 5:
            emit("AdministrativeNotificationRequired", f"drive-scan:{run['id']}",
                 {"code": "DRIVE_SCAN_DELAYED", "operation_id": run["id"]})
        LOG.warning("Faculty Drive scan %s delayed (%s)", run["id"], code)
        return False
    execute("UPDATE faheem_mvp.drive_scan_runs SET failure_count=0,error_code=NULL,next_attempt_at=NULL WHERE id=%s",
            (run["id"],))
    complete = one("SELECT completed_at FROM faheem_mvp.drive_scan_runs WHERE id=%s", (run["id"],))["completed_at"]
    if complete:
        execute("UPDATE faheem_mvp.drive_rescan_requests SET completed_at=%s WHERE scan_id=%s AND completed_at IS NULL",
                (complete, run["id"]))
    return bool(complete)


@transaction.atomic
def request_copy_check(actor, copy, evidence):
    require(EVIDENCE.fullmatch(evidence), 403)
    if type(copy) is int or (isinstance(copy, str) and copy.isdigit()):
        copy_id = int(copy)
        require(allows(actor, "publication"), 403)
        current = one("""
            SELECT id,provider_id FROM faheem_mvp.managed_copies WHERE id=%s AND revoked_at IS NULL FOR UPDATE
        """, (copy_id,))
        require(current, 404)
        execute("""
            INSERT INTO faheem_mvp.managed_copy_checks (kind,reference,provider_id,state,checked_at)
            VALUES ('marks',%s,%s,'unavailable','1970-01-01')
            ON CONFLICT (kind,reference) DO UPDATE SET checked_at='1970-01-01'
        """, (str(copy_id), current["provider_id"]))
        audit("managed_copy_reconciliation_requested", actor, copy_id, evidence)
        return
    require(allows(actor, "publication") or allows(actor, "content"), 403)
    material = one("""
        SELECT id,provider_id FROM faheem_mvp.educational_materials WHERE id=%s AND withdrawn_at IS NULL FOR UPDATE
    """, (str(copy),))
    require(material, 404)
    execute("""
        INSERT INTO faheem_mvp.managed_copy_checks
            (kind,reference,provider_id,state,checked_at,download_check_requested_at)
        VALUES ('material',%s,%s,'unavailable','1970-01-01',now())
        ON CONFLICT (kind,reference) DO UPDATE SET checked_at='1970-01-01',download_check_requested_at=now()
    """, (str(material["id"]), material["provider_id"]))
    audit("managed_material_reconciliation_requested", actor, material["id"], evidence)


def scan(*, requested_only=False):
    official = config("official_ingestion")
    teaching = config("content_publication") and config("teaching_sync_mode") in {"polling", "polling_and_rescan"}
    if recovery_held() or not (official or teaching):
        return
    with _operational_lock(1) as locked:
        if not locked:
            return
        drive = GoogleDrive()
        roots = query("""
            SELECT r.*,COALESCE(
                (SELECT started_at FROM faheem_mvp.drive_scan_runs WHERE root_id=r.id AND state='running'),
                (SELECT max(completed_at) FROM faheem_mvp.drive_scan_runs WHERE root_id=r.id AND state='completed'),
                r.approved_at
            ) AS waiting_since
            FROM faheem_mvp.faculty_roots r
            WHERE r.active AND ((%s AND r.scope_id IS NOT NULL) OR (%s AND r.scope_id IS NULL))
            AND (NOT %s OR EXISTS (
                SELECT 1 FROM faheem_mvp.drive_rescan_requests q WHERE q.root_id=r.id AND q.completed_at IS NULL
            ) OR EXISTS (
                SELECT 1 FROM faheem_mvp.drive_scan_runs run WHERE run.root_id=r.id AND run.state='running'
            )) ORDER BY waiting_since,r.id
        """, (official, teaching, requested_only))
        ordinary = [root for root in roots if root["scope_id"] is None]
        if not requested_only and official and ordinary and ordinary[0]["waiting_since"] <= now() - IMPORT_AGING_LIMIT:
            _scan_route(drive, ordinary.pop(0), page_limit=1, reconcile_limit=1)
        scopes = {root["scope_id"] for root in roots if root["scope_id"] is not None and _scan_route(drive, root)}
        for scope in sorted(scopes):
            deferred = one("""
                SELECT 1 FROM faheem_mvp.faculty_roots r WHERE r.active AND r.scope_id=%s AND (
                    EXISTS (SELECT 1 FROM faheem_mvp.drive_scan_runs s WHERE s.root_id=r.id AND s.state='running')
                    OR NOT EXISTS (SELECT 1 FROM faheem_mvp.drive_scan_runs s WHERE s.root_id=r.id AND s.state='completed')
                )
            """, (scope,))
            if not deferred:
                prepare_marks(scope)
        for root in ordinary:
            _scan_route(drive, root)


def dispatch_marks(queue=None):
    if recovery_held() or not config("official_ingestion"):
        return
    queue = queue or queue_connection()
    jobs = query("""
        SELECT id FROM faheem_mvp.processing_jobs
        WHERE state IN ('queued','running','waiting_source','extracting')
          AND (lease_until IS NULL OR lease_until<=now())
          AND (next_attempt_at IS NULL OR next_attempt_at<=now())
        ORDER BY updated_at,id LIMIT 100
    """)
    for job in jobs:
        enqueue(queue, "marks", job["id"])


@transaction.atomic
def reextract(actor, reference, evidence):
    require(allows(actor, "operations") and config("official_ingestion") and EVIDENCE.fullmatch(evidence), 403)
    target = one("SELECT scope_id FROM faheem_mvp.processing_jobs WHERE id=%s", (reference,))
    require(target, 404)
    scope = one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (target["scope_id"],))
    job = one("SELECT * FROM faheem_mvp.processing_jobs WHERE id=%s FOR UPDATE", (reference,))
    require(job["state"] in {"blocked", "pending", "no_change", "superseded", "published"}, 409)
    preferred = source_priority(job["scope_id"], include_rejected=True)
    require(preferred and preferred["id"] == job["observation_id"] and preferred["availability"] == "available", 409)
    existing = one("""
        SELECT * FROM faheem_mvp.processing_jobs WHERE observation_id=%s AND expected_version=%s FOR UPDATE
    """, (job["observation_id"], scope["version"]))
    if existing:
        require(existing["state"] in {"blocked", "pending", "no_change", "superseded"}, 409)
        reference, attempt = existing["id"], existing["attempt"] + 1
        execute("""
            UPDATE faheem_mvp.processing_jobs SET state='queued',attempt=%s,sequence=0,reason=NULL,failure_count=0,
                lease_until=NULL,next_attempt_at=NULL,updated_at=now() WHERE id=%s
        """, (attempt, reference))
    else:
        attempt = 1
        reference = insert("processing_jobs", {"id": uuid4(), "scope_id": job["scope_id"],
            "revision_id": job["revision_id"], "observation_id": job["observation_id"],
            "parser_profile_id": preferred["parser_profile_id"], "expected_version": scope["version"]}, returning="id")
    insert("processing_attempts", {"job_id": reference, "attempt": attempt, "state": "queued"})
    emit("MarksReextractionRequested", f"reextract:{reference}:{attempt}", {"operation_id": reference})
    audit("marks_reextraction_requested", actor, reference, evidence)
    return reference


@transaction.atomic
def resolve_row_review(actor, job, attempt, key, resolution, evidence):
    require(allows(actor, "operations") and allows(actor, "identity") and EVIDENCE.fullmatch(evidence), 403)
    require(resolution in {"reconciled", "dismissed"} and len(key) <= 50, 422)
    require(execute("""
        UPDATE faheem_mvp.processing_row_evidence SET reviewed_at=now(),reviewed_by=%s,review_ref=%s,resolution=%s
        WHERE job_id=%s AND attempt=%s AND evidence_key=%s AND reviewed_at IS NULL
          AND disposition NOT IN ('applied','unchanged','duplicate')
    """, (actor, evidence, resolution, job, attempt, key)), 409)
    audit("processing_row_evidence_reviewed", actor, f"{job}/{attempt}/{key}", evidence)


def enqueue_guides():
    if recovery_held():
        return
    with _operational_lock(6) as locked:
        if not locked:
            return
        expire_guides()
        queue = queue_connection()
        for row in query("""
            SELECT id FROM faheem_mvp.guide_requests WHERE state='queued' AND dispatch_token IS NULL
            ORDER BY requested_at,id LIMIT 50
        """):
            enqueue(queue, "guides", row["id"])


@transaction.atomic
def _deliver_event():
    event = one("""
        SELECT * FROM faheem_mvp.outbox_events WHERE delivered_at IS NULL AND blocked_at IS NULL
          AND available_at<=statement_timestamp()
        ORDER BY available_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
    """)
    if not event:
        return False
    try:
        with transaction.atomic():
            _consume_event(event)
    except Exception as error:
        count = event["failure_count"] + 1
        code = "UNSUPPORTED_EVENT" if isinstance(error, Rejected) and error.code == "UNSUPPORTED_EVENT" else "OUTBOX_CONSUMER_FAILED"
        LOG.warning("Outbox event %s deferred (%s)", event["id"], type(error).__name__)
        execute("""
            UPDATE faheem_mvp.outbox_events SET failure_count=%s,failure_code=%s,available_at=%s,
                blocked_at=CASE WHEN %s THEN now() END WHERE id=%s
        """, (count, code,
              now() + timedelta(seconds=min(900, 30 * 2 ** min(5, count - 1))), count >= 6, event["id"]))
    return True


def _consume_event(event):
    if event["type"] == "MarksReextractionRequested":
        consumer = "marks_reextraction"
    elif event["type"] in _EVALUATION:
        consumer = "academic_evaluation"
    elif event["type"] == "AdministrativeNotificationRequired":
        consumer = "notification_intake"
    elif event["type"] == "ManagedMaterialCopyCheckRequested":
        consumer = "managed_copy_monitor"
    else:
        require(False, 422, "UNSUPPORTED_EVENT")
    if consumer == "academic_evaluation" and not _refresh_evaluation_batch(event):
        return
    if insert("consumer_receipts", {"event_id": event["id"], "consumer": consumer}, ignore=True):
        if consumer == "marks_reextraction":
            enqueue(queue_connection(), "marks", event["payload"]["operation_id"])
        elif consumer == "managed_copy_monitor":
            execute("""
                INSERT INTO faheem_mvp.managed_copy_checks AS c
                    (kind,reference,provider_id,state,checked_at,download_check_requested_at)
                SELECT 'material',m.id::text,m.provider_id,'unavailable','1970-01-01',%s
                FROM faheem_mvp.educational_materials m WHERE m.id=%s AND m.withdrawn_at IS NULL
                ON CONFLICT (kind,reference) DO UPDATE SET download_check_requested_at=GREATEST(
                    c.download_check_requested_at,excluded.download_check_requested_at)
            """, (event["payload"]["observed_at"], event["payload"]["material_id"]))
        elif consumer == "notification_intake":
            scope = "content" if event["payload"].get("recipient_scope") == "content" else "alerts"
            recipients = [row["telegram_id"] for row in query("SELECT telegram_id FROM faheem_mvp.telegram_admins WHERE active")
                          if allows(row["telegram_id"], scope)]
            for recipient in recipients:
                insert("notification_attempts", {"id": uuid4(), "event_id": event["id"], "telegram_id": recipient,
                    "attempt_kind": "initial", "state": "pending"}, ignore=True)
            if not recipients:
                audit("alert_no_recipients", None, event["id"])
    execute("UPDATE faheem_mvp.outbox_events SET delivered_at=now(),failure_code=NULL WHERE id=%s", (event["id"],))


def _refresh_evaluation_batch(event):
    records = sorted(event["payload"]["record_ids"])
    start = event["evaluation_offset"]
    refreshed = refresh_evaluations(records[start:], limit=_EVALUATION_BATCH_SIZE)
    # The offset counts positions in the original event, including records already current.
    stop = bisect_right(records, refreshed[-1], lo=start) if len(refreshed) == _EVALUATION_BATCH_SIZE else len(records)
    complete = stop == len(records)
    execute("""
        UPDATE faheem_mvp.outbox_events
        SET evaluation_offset=%s,available_at=CASE WHEN %s THEN available_at ELSE clock_timestamp() END,
            failure_count=0,failure_code=NULL
        WHERE id=%s
    """, (stop, complete, event["id"]))
    return complete


@transaction.atomic
def retry_outbox(actor, reference, evidence):
    require(allows(actor, "operations") and EVIDENCE.fullmatch(evidence), 403)
    require(execute("""
        UPDATE faheem_mvp.outbox_events SET failure_count=0,failure_code=NULL,blocked_at=NULL,available_at=now()
        WHERE id=%s AND delivered_at IS NULL AND failure_count>0
    """, (reference,)), 409)
    audit("outbox_retry_requested", actor, reference, evidence)


def dispatch_events():
    for _ in range(50):
        if not _deliver_event():
            return


def send_alerts(send):
    execute("""
        UPDATE faheem_mvp.notification_attempts SET state='unknown',updated_at=now()
        WHERE state='sending' AND updated_at<now()-interval '3 minutes'
    """)
    window = max(0, int(config("alert_window_minutes") or 0))
    recipients = query("""
        SELECT telegram_id FROM faheem_mvp.notification_attempts
        WHERE state='pending'
        GROUP BY telegram_id
        HAVING %s = 0 OR bool_or(attempt_kind='manual') OR min(updated_at)<=now()-make_interval(mins => %s)
        ORDER BY telegram_id LIMIT 50
    """, (window, window))
    for row in recipients:
        recipient = row["telegram_id"]
        with transaction.atomic():
            pending = query("""
                SELECT id,event_id FROM faheem_mvp.notification_attempts WHERE state='pending' AND telegram_id=%s
                ORDER BY updated_at,id LIMIT 50 FOR UPDATE SKIP LOCKED
            """, (recipient,))
            if not pending:
                continue
            ids = [item["id"] for item in pending]
            execute("""
                UPDATE faheem_mvp.notification_attempts SET state='sending',updated_at=now() WHERE id=ANY(%s::uuid[])
            """, (ids,))
        events = query("""
            SELECT n.id,e.payload->>'code' AS code,
                   CASE WHEN e.payload->>'recipient_scope'='content' THEN 'content' ELSE 'alerts' END AS scope
            FROM faheem_mvp.notification_attempts n JOIN faheem_mvp.outbox_events e ON e.id=n.event_id
            WHERE n.id=ANY(%s::uuid[])
        """, (ids,))
        scopes = {item["scope"] for item in events if allows(recipient, item["scope"])}
        allowed = [item["id"] for item in events if item["scope"] in scopes and item["code"] in _ALERTS]
        codes = Counter(item["code"] for item in events if item["id"] in allowed)
        message = "\n".join(f"{label} · {codes[code]}" for code, label in _ALERTS.items() if codes[code])
        result = send(recipient, message) if message else "failed"
        execute("""
            UPDATE faheem_mvp.notification_attempts SET state=CASE WHEN id=ANY(%s::uuid[]) THEN %s ELSE 'failed' END,
            updated_at=now() WHERE id=ANY(%s::uuid[]) AND state='sending'
        """, (allowed, result, ids))


def deliver_effects(send):
    if recovery_held():
        return
    with _operational_lock(5) as locked:
        if locked:
            dispatch_events()
            send_alerts(send)


@transaction.atomic
def resend(actor, previous, reason, accept_unknown=False):
    require(allows(actor, "alerts"), 403)
    prior = one("SELECT * FROM faheem_mvp.notification_attempts WHERE id=%s FOR UPDATE", (previous,))
    require(prior and (prior["state"] == "failed" or (accept_unknown and prior["state"] == "unknown")), 409)
    require(not one("""
        SELECT 1 FROM faheem_mvp.notification_attempts WHERE event_id=%s AND telegram_id=%s AND state IN ('pending','sending')
    """, (prior["event_id"], prior["telegram_id"])), 409)
    insert("notification_attempts", {"id": uuid4(), "event_id": prior["event_id"], "telegram_id": prior["telegram_id"],
        "attempt_kind": "manual", "state": "pending", "requested_by": actor, "reason": reason})
    audit("alert_manual_resend_requested", actor, previous, reason)


def _queue_depth():
    try:
        queue = queue_connection()
        return {kind: queue.llen(queue_key(kind)) for kind in ("marks", "guides")}
    except RedisError:
        return None


def _delivery_backlog():
    return one("""
        SELECT count(*) FILTER (WHERE blocked_at IS NULL AND available_at<=now()) AS count,
               min(CASE WHEN evaluation_offset>0 THEN created_at ELSE available_at END)
                   FILTER (WHERE blocked_at IS NULL AND available_at<=now()) AS oldest,
               count(*) FILTER (WHERE blocked_at IS NOT NULL) AS blocked,
               count(*) FILTER (WHERE blocked_at IS NULL AND available_at<=now()
                   AND (CASE WHEN evaluation_offset>0 THEN created_at ELSE available_at END)<now()-%s::interval) AS overdue
        FROM faheem_mvp.outbox_events WHERE delivered_at IS NULL
    """, (timedelta(seconds=config("ops_outbox_lag_seconds")),))


def _source_freshness():
    return one("""
        SELECT max(extract(epoch FROM now()-COALESCE(s.last_completed,r.approved_at)))::integer AS drive_poll_age_seconds,
               count(*) FILTER (WHERE COALESCE(s.last_completed,r.approved_at)<now()-%s::interval) AS stale_drive_roots,
               count(*) FILTER (WHERE latest.failure_count>0) AS drive_scan_failures,
               (SELECT count(*) FROM faheem_mvp.drive_file_dispositions d
                JOIN faheem_mvp.faculty_roots fr ON fr.id=d.root_id WHERE fr.active) AS quarantined_drive_files
        FROM faheem_mvp.faculty_roots r LEFT JOIN LATERAL (
            SELECT max(completed_at) AS last_completed FROM faheem_mvp.drive_scan_runs WHERE root_id=r.id AND state='completed'
        ) s ON true LEFT JOIN LATERAL (
            SELECT failure_count FROM faheem_mvp.drive_scan_runs WHERE root_id=r.id ORDER BY started_at DESC LIMIT 1
        ) latest ON true
        WHERE r.active AND ((r.scope_id IS NOT NULL AND %s) OR (r.scope_id IS NULL AND %s))
    """, (timedelta(minutes=3 * max(1, config("poll_interval_minutes"))),
          config("official_ingestion"), config("content_publication")))


def _drive_sync_lag():
    """Measure redacted provider change-to-discovery and change-to-visibility lag over 24 hours."""
    discovery = one("""
        SELECT count(*) AS samples,
               round(percentile_cont(0.95) WITHIN GROUP (
                   ORDER BY GREATEST(0, extract(epoch FROM o.observed_at-o.modified_at))
               )::numeric,1)::double precision AS p95_seconds,
               max(GREATEST(0, extract(epoch FROM o.observed_at-o.modified_at)))::integer AS max_seconds
        FROM faheem_mvp.source_metadata_observations o
        WHERE o.revision_id IS NOT NULL AND o.observed_at>now()-interval '1 day'
    """)
    visibility = one("""
        WITH items AS (
            SELECT GREATEST(0, extract(epoch FROM p.committed_at-o.modified_at)) AS lag_seconds
            FROM faheem_mvp.publication_versions p
            JOIN faheem_mvp.processing_jobs j ON j.id=p.job_id
            JOIN faheem_mvp.source_metadata_observations o ON o.id=j.observation_id
            WHERE p.committed_at>now()-interval '1 day'
            UNION ALL
            SELECT GREATEST(0, extract(epoch FROM m.published_at-o.modified_at)) AS lag_seconds
            FROM faheem_mvp.educational_materials m
            JOIN LATERAL (
                SELECT o.modified_at FROM faheem_mvp.source_metadata_observations o
                WHERE o.revision_id=m.source_revision_id
                ORDER BY (o.observed_at<=m.published_at) DESC,o.provider_version DESC LIMIT 1
            ) o ON true
            WHERE m.source_class='faculty' AND m.published_at>now()-interval '1 day'
        )
        SELECT count(*) AS samples,
               round(percentile_cont(0.95) WITHIN GROUP (ORDER BY lag_seconds)::numeric,1)::double precision AS p95_seconds,
               max(lag_seconds)::integer AS max_seconds
        FROM items
    """)
    return {"change_to_discovery": discovery, "change_to_visibility": visibility}


def _derived_freshness():
    return one("""
        SELECT count(*) AS derived_state_stale_total,
               count(*) FILTER (WHERE invalidated_at<now()-%s::interval) AS overdue
        FROM faheem_mvp.derived_academic_states
        WHERE input_revision IS DISTINCT FROM computed_revision
    """, (timedelta(seconds=config("ops_projection_lag_seconds")),))


@transaction.atomic
def monitor_operations():
    if recovery_held() or not one("SELECT pg_try_advisory_xact_lock(704842,4) AS acquired")["acquired"]:
        return
    pending = _delivery_backlog()
    queues = _queue_depth()
    observations = {
        "DRIVE_POLL_STALE": _source_freshness()["stale_drive_roots"],
        "DERIVED_STATE_STALE": _derived_freshness()["overdue"] if config("ops_projection_lag_seconds") else 0,
        "OUTBOX_BACKLOG": pending["overdue"] if config("ops_outbox_lag_seconds") else 0,
        "OUTBOX_BLOCKED": pending["blocked"],
        "QUEUE_UNAVAILABLE": int(queues is None),
    }
    for code, count in observations.items():
        if not count:
            execute("UPDATE faheem_mvp.operational_incidents SET closed_at=now() WHERE code=%s AND closed_at IS NULL", (code,))
            continue
        incident = insert("operational_incidents", {"id": uuid4(), "code": code, "observed_count": count},
                          returning="id", ignore=True)
        if incident:
            emit("AdministrativeNotificationRequired", f"operational-incident:{incident}", {"code": code, "operation_id": incident})
            LOG.warning("Operational incident opened (%s, count=%s)", code, count)
        else:
            execute("""
                UPDATE faheem_mvp.operational_incidents SET observed_count=%s
                WHERE code=%s AND closed_at IS NULL AND observed_count<>%s
            """, (count, code, count))


def operational_metrics():
    pending = _delivery_backlog()
    stages = one("""
        SELECT (SELECT round(avg(extract(epoch FROM terminal_at-started_at))::numeric,2)
                    FROM faheem_mvp.processing_attempts WHERE terminal_at>now()-interval '1 day') AS mean_attempt_seconds_24h,
               (SELECT count(*) FROM faheem_mvp.processing_row_evidence e JOIN faheem_mvp.processing_attempts a
                 ON a.job_id=e.job_id AND a.attempt=e.attempt
                 WHERE a.terminal_at>now()-interval '1 day'
                 AND e.evidence_key LIKE 'page:%%'
                 AND e.disposition NOT IN ('applied','unchanged','duplicate')) AS rows_excluded_24h,
               (SELECT count(*) FROM faheem_mvp.processing_attempts WHERE terminal_at>now()-interval '1 day'
                 AND reason='PUBLICATION_COMMIT_FAILED') AS publication_commit_failures_24h,
               (SELECT count(*) FROM faheem_mvp.notification_attempts WHERE updated_at>now()-interval '1 day'
                 AND state='failed') AS telegram_alert_failures_24h
    """)
    return {**_source_freshness(), "drive_sync_lag_last_day": _drive_sync_lag(),
            "derived_state_stale_total": _derived_freshness()["derived_state_stale_total"],
            "outbox_pending_age_seconds": max(0, round((now() - pending["oldest"]).total_seconds())) if pending["oldest"] else 0,
            "request_latency_last_hour": request_latency(), "operations_last_day": stages,
            "open_incidents": query("""
                SELECT id,code,observed_count,opened_at FROM faheem_mvp.operational_incidents
                WHERE closed_at IS NULL ORDER BY code
            """)}


def status():
    scan_at = one("SELECT max(completed_at) AS last FROM faheem_mvp.drive_scan_runs WHERE state='completed'")["last"]
    pending = _delivery_backlog()
    states = {row["state"]: row["count"] for row in query("SELECT state,count(*) AS count FROM faheem_mvp.processing_jobs GROUP BY state")}
    depth = _queue_depth()
    stages = one("""
        SELECT
            (SELECT round(extract(epoch FROM now()-min(updated_at))) FROM faheem_mvp.processing_jobs
                WHERE state IN ('queued','running','waiting_source','extracting')) AS oldest_marks_seconds,
            (SELECT round(extract(epoch FROM now()-min(requested_at))) FROM faheem_mvp.guide_requests
                WHERE state='queued') AS oldest_guide_seconds,
            (SELECT count(*) FROM faheem_mvp.guide_requests WHERE completed_at>now()-interval '1 day') AS guides_completed_24h,
            (SELECT count(*) FROM faheem_mvp.guide_requests WHERE completed_at>now()-interval '1 day'
                AND failure_code IS NOT NULL) AS guide_failures_24h,
            (SELECT count(*) FROM faheem_mvp.processing_jobs WHERE state='blocked'
                AND updated_at>now()-interval '1 day') AS extraction_blocks_24h,
            (SELECT count(*) FROM faheem_mvp.notification_attempts WHERE state='unknown') AS unknown_alert_sends,
            (SELECT count(*) FROM faheem_mvp.student_reports WHERE state='unknown') AS unknown_report_sends,
            (SELECT count(*) FROM faheem_mvp.password_reset_deliveries WHERE state='unknown') AS unknown_reset_sends,
            (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()) AS database_connections
    """)
    return {"last_completed_drive_scan": scan_at, "processing_by_state": states, "stages": stages,
            "deliverable_outbox_count": pending["count"], "oldest_deliverable_outbox": pending["oldest"],
            "blocked_outbox_count": pending["blocked"],
            "queue_depth": depth, "recovery_hold": recovery_held(), **_source_freshness(),
            "derived_state_stale_total": _derived_freshness()["derived_state_stale_total"],
            "pending_rescans": one("SELECT count(*) AS count FROM faheem_mvp.drive_rescan_requests WHERE completed_at IS NULL")["count"],
            "unavailable_managed_copies": one("""
                SELECT count(*) AS count FROM faheem_mvp.managed_copy_checks c
                WHERE c.state='unavailable' AND (
                    (c.kind='marks' AND EXISTS (
                        SELECT 1 FROM faheem_mvp.managed_copies m WHERE m.id::text=c.reference AND m.revoked_at IS NULL
                    ))
                    OR (c.kind='material' AND EXISTS (
                        SELECT 1 FROM faheem_mvp.educational_materials m WHERE m.id::text=c.reference AND m.withdrawn_at IS NULL
                    ))
                )
            """)["count"],
            "queued_faculty_materials": one("SELECT count(*) AS count FROM faheem_mvp.faculty_material_jobs WHERE state='queued'")["count"]}


def operation_status(reference, *, include_deliveries=False):
    marks = one("""
        SELECT j.scope_id,j.state,j.reason,j.attempt,j.sequence,j.updated_at,j.next_attempt_at,j.parser_profile_id,
               p.version AS committed_version,p.committed_at
        FROM faheem_mvp.processing_jobs j LEFT JOIN faheem_mvp.publication_versions p ON p.job_id=j.id
        WHERE j.id=%s
    """, (reference,))
    if marks:
        marks["attempts"] = query("""
            SELECT attempt,state,last_sequence,started_at,terminal_at,reason,layout_id FROM faheem_mvp.processing_attempts
            WHERE job_id=%s ORDER BY attempt DESC LIMIT 5
        """, (reference,))
        marks["row_dispositions"] = query("""
            SELECT disposition,resolution,count(*) AS rows
            FROM faheem_mvp.processing_row_evidence
            WHERE job_id=%s AND attempt=%s
            GROUP BY disposition,resolution ORDER BY disposition,resolution
        """, (reference, marks["attempt"]))
        result = {"kind": "marks", **marks}
    else:
        result = one("""
            SELECT 'rescan' AS kind,q.root_id,q.requested_at,q.completed_at,q.scan_id,
                   COALESCE(s.state,'queued') AS state,s.error_code,s.next_attempt_at
            FROM faheem_mvp.drive_rescan_requests q LEFT JOIN faheem_mvp.drive_scan_runs s ON s.id=q.scan_id
            WHERE q.id=%s
        """, (reference,))
        if not result:
            result = one("""
                SELECT 'incident' AS kind,code,observed_count,opened_at,closed_at
                FROM faheem_mvp.operational_incidents WHERE id=%s
            """, (reference,))
        if not result:
            result = one("""
                SELECT 'scan' AS kind,state,completed_at,error_code,next_attempt_at
                FROM faheem_mvp.drive_scan_runs WHERE id=%s
            """, (reference,))
        if not result:
            result = one("""
                SELECT 'guide' AS kind,state,failure_code,model_version,requested_at,completed_at,elapsed_ms
                FROM faheem_mvp.guide_requests WHERE id=%s
            """, (reference,))
        if not result:
            result = one("""
                SELECT 'student_report' AS kind,state,requested_at,updated_at,attempts
                FROM faheem_mvp.student_reports WHERE id=%s
            """, (reference,))
        if not result:
            result = one("""
                SELECT 'outbox' AS kind,type,failure_code,failure_count,available_at,delivered_at,blocked_at,
                       evaluation_offset AS evaluation_records_processed
                FROM faheem_mvp.outbox_events WHERE id=%s
            """, (reference,))
    if result and include_deliveries:
        result["deliveries"] = query("""
            SELECT n.id,n.state,n.updated_at FROM faheem_mvp.notification_attempts n
            JOIN faheem_mvp.outbox_events e ON e.id=n.event_id
            WHERE e.payload->>'operation_id'=%s ORDER BY n.updated_at DESC,n.id LIMIT 5
        """, (str(reference),))
    return result


def export_processing_evidence(reference):
    status = operation_status(reference)
    require(status and status["kind"] == "marks", 404)
    counts = query("""
        SELECT attempt,disposition,resolution,count(*) AS rows
        FROM faheem_mvp.processing_row_evidence WHERE job_id=%s
        GROUP BY attempt,disposition,resolution ORDER BY attempt,disposition,resolution
    """, (reference,))
    durable = query("""
        SELECT attempt,evidence_key,row_ref,disposition,reason_code,
               retained_revision_id,retained_row_ref,retained_publication_version,
               resolution,review_ref,reviewed_at
        FROM faheem_mvp.processing_row_evidence
        WHERE job_id=%s AND (retained_revision_id IS NOT NULL OR reason_code IS NOT NULL OR resolution IS NOT NULL
                             OR disposition NOT IN ('applied','unchanged'))
        ORDER BY attempt,evidence_key
    """, (reference,))
    return {
        "schema_version": 1,
        "operation_id": reference,
        "operation": status,
        "row_dispositions": counts,
        "durable_evidence": durable,
    }


@transaction.atomic
def _expire_security_audit():
    execute("""
        INSERT INTO faheem_mvp.recovery_decision_evidence (audit_id,action,actor_id,subject_ref,evidence_ref,recorded_at)
        SELECT id,action,actor_id,subject_ref,evidence_ref,created_at FROM faheem_mvp.security_audit
        WHERE created_at<now()-interval '90 days' AND action=ANY(%s::text[])
        ON CONFLICT (audit_id) DO NOTHING
    """, (list(_RECOVERY_ACTIONS),))
    execute("DELETE FROM faheem_mvp.security_audit WHERE created_at<now()-interval '90 days'")


def recovery_evidence(subject):
    require(len(subject) <= 256, 422)
    return query("""
        SELECT audit_id,action,actor_id,subject_ref,evidence_ref,recorded_at
        FROM faheem_mvp.recovery_decision_evidence WHERE subject_ref=%s
        UNION ALL
        SELECT id,action,actor_id,subject_ref,evidence_ref,created_at
        FROM faheem_mvp.security_audit WHERE subject_ref=%s AND action=ANY(%s::text[])
        ORDER BY recorded_at DESC,audit_id DESC LIMIT 50
    """, (subject, subject, list(_RECOVERY_ACTIONS)))


def _verify_retired_copy(drive, provider_id):
    """Attempt guarded managed-copy deletion without aborting sibling cleanup on transient failures."""
    try:
        return bool(drive.delete_managed(provider_id))
    except (DriveError, GoogleAuthError, OSError, ValueError, httpx.HTTPError):
        return False


def run_retention(drive=None):
    if recovery_held():
        return
    _expire_security_audit()
    for statement in (
        "DELETE FROM faheem_mvp.claim_candidates WHERE expires_at<now()",
        "DELETE FROM faheem_mvp.identity_challenges WHERE expires_at<now()",
        "DELETE FROM faheem_mvp.record_claim_invitations WHERE expires_at<now()",
        "DELETE FROM faheem_mvp.mvp_rate_limits WHERE expires_at<now()-interval '15 minutes'",
        "DELETE FROM faheem_mvp.student_sessions WHERE expires_at<now()",
        "DELETE FROM faheem_mvp.password_reset_requests WHERE requested_at<now()-interval '1 day'",
        """DELETE FROM faheem_mvp.student_reports WHERE updated_at<now()-interval '30 days'
           AND state IN ('sent','failed','unknown')""",
        "DELETE FROM faheem_mvp.request_latency_samples WHERE observed_at<now()-interval '30 days'",
        "DELETE FROM faheem_mvp.operational_incidents WHERE closed_at<now()-interval '30 days'",
        "DELETE FROM faheem_mvp.drive_file_dispositions WHERE observed_at<now()-interval '30 days'",
        """DELETE FROM faheem_mvp.drive_scan_runs r WHERE r.state<>'running'
           AND COALESCE(r.completed_at,r.started_at)<now()-interval '90 days'
           AND NOT EXISTS (SELECT 1 FROM faheem_mvp.drive_files f WHERE f.last_scan_id=r.id)
           AND NOT EXISTS (SELECT 1 FROM faheem_mvp.drive_rescan_requests q WHERE q.scan_id=r.id)""",
        """DELETE FROM faheem_mvp.notification_attempts WHERE updated_at<now()-interval '30 days'
           AND state IN ('sent','failed','unknown')""",
        "DELETE FROM faheem_mvp.telegram_updates WHERE completed_at<now()-interval '30 days'",
        "DELETE FROM faheem_mvp.telegram_callbacks WHERE expires_at<now()",
        """DELETE FROM faheem_mvp.managed_copy_checks c WHERE
           (c.kind='marks' AND NOT EXISTS (
               SELECT 1 FROM faheem_mvp.managed_copies m WHERE m.id::text=c.reference AND m.revoked_at IS NULL
           ))
           OR (c.kind='material' AND NOT EXISTS (
               SELECT 1 FROM faheem_mvp.educational_materials m WHERE m.id::text=c.reference AND m.withdrawn_at IS NULL
           ))""",
    ):
        execute(statement)
    for row in query("""
        UPDATE faheem_mvp.contributions
        SET state='rejected',scanner_state=COALESCE(scanner_state,'unavailable')
        WHERE state='submitted' AND created_at<now()-interval '7 days'
        RETURNING id
    """):
        audit("contribution_quarantine_expired", None, row["id"])
    for row in query("""
        SELECT job_id,attempt,digest FROM faheem_mvp.processing_artifacts WHERE expires_at<=now() AND deleted_at IS NULL LIMIT 100
    """):
        keys = (row["job_id"], row["attempt"], row["digest"])
        artifact_path(*keys).unlink(missing_ok=True)
        execute("UPDATE faheem_mvp.processing_artifacts SET deleted_at=now() WHERE job_id=%s AND attempt=%s AND digest=%s", keys)
    for row in query("""
        SELECT r.id,r.snapshot_ref FROM faheem_mvp.source_revisions r WHERE r.snapshot_deleted_at IS NULL
        AND r.created_at<now()-interval '30 days'
        AND NOT EXISTS (SELECT 1 FROM faheem_mvp.current_grades g WHERE g.source_revision_id=r.id)
        AND NOT EXISTS (SELECT 1 FROM faheem_mvp.processing_jobs j WHERE j.revision_id=r.id
                        AND j.state IN ('queued','running','waiting_source','paused'))
        AND NOT EXISTS (SELECT 1 FROM faheem_mvp.drive_files f WHERE f.id=r.file_id
                        AND f.availability IN ('available','unavailable') AND r.id=(
                            SELECT o.revision_id FROM faheem_mvp.source_metadata_observations o WHERE o.file_id=f.id
                            ORDER BY o.provider_version DESC LIMIT 1))
        LIMIT 100
    """):
        private_path("snapshots", row["snapshot_ref"] + ".pdf").unlink(missing_ok=True)
        execute("UPDATE faheem_mvp.source_revisions SET snapshot_deleted_at=now() WHERE id=%s", (row["id"],))
    if config("managed_deletion"):
        drive = drive or GoogleDrive()
        for table, revoked in (("managed_copies", "revoked_at"), ("educational_materials", "withdrawn_at")):
            for row in query(f"SELECT id FROM faheem_mvp.{table} WHERE {revoked} IS NOT NULL AND deletion_verified_at IS NULL LIMIT 50"):
                with transaction.atomic():
                    current = one(f"""
                        SELECT provider_id FROM faheem_mvp.{table} WHERE id=%s AND {revoked} IS NOT NULL
                        AND deletion_verified_at IS NULL FOR UPDATE
                    """, (row["id"],))
                    if current and _verify_retired_copy(drive, current["provider_id"]):
                        execute(f"UPDATE faheem_mvp.{table} SET deletion_verified_at=now() WHERE id=%s", (row["id"],))
        for row in query("""
            SELECT r.provider_id FROM faheem_mvp.retired_managed_files r WHERE r.deletion_verified_at IS NULL
            AND NOT EXISTS (SELECT 1 FROM faheem_mvp.managed_copies m WHERE m.provider_id=r.provider_id)
            AND NOT EXISTS (SELECT 1 FROM faheem_mvp.educational_materials m WHERE m.provider_id=r.provider_id)
            ORDER BY r.retired_at LIMIT 25
        """):
            if _verify_retired_copy(drive, row["provider_id"]):
                execute("UPDATE faheem_mvp.retired_managed_files SET deletion_verified_at=now() WHERE provider_id=%s",
                        (row["provider_id"],))


CHECKPOINT_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)
CURRENT_CHECKPOINT_VERSION = CHECKPOINT_VERSIONS[-1]


def checkpoint(version=CURRENT_CHECKPOINT_VERSION):
    key = config("checkpoint_key")
    require(len(key) >= 32, 503, "CHECKPOINT_KEY_UNCONFIGURED")
    fingerprint = hashlib.sha256()
    with transaction.atomic():
        execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        legacy = (
            ("publication_scopes", "id,version,fingerprint", "id"),
            ("current_grades", "scope_id,academic_record_id,final_mark,evidence_digest", "scope_id,academic_record_id"),
            ("educational_materials", "id,digest,withdrawn_at::text AS withdrawn_at", "id"),
            ("managed_copies", "id,revision_id,revoked_at::text AS revoked_at", "id"),
        )
        current = (
            ("publication_scopes", "id,version,fingerprint,accepted_observation_id", "id"),
            ("current_grades", "scope_id,academic_record_id,publication_version,final_mark,missing_reason,components,"
                               "source_revision_id,source_row_ref,evidence_digest", "scope_id,academic_record_id"),
            ("educational_materials", "id,digest,provider_id,archived_at,withdrawn_at,deletion_verified_at", "id"),
            ("managed_copies", "id,revision_id,provider_id,revoked_at,deletion_verified_at", "id"),
            ("retired_managed_files", "provider_id,retired_at,deletion_verified_at", "provider_id"),
            ("study_tips", "id,state,withdrawn_at", "id"),
            ("course_resources", "id,material_id,withdrawn_at", "id"),
            ("academic_records", "id,replaced_by", "id"),
            ("yearly_exam_identities", "academic_year_id,exam_number,academic_record_id", "academic_year_id,exam_number"),
            ("academic_account_links", "id,account_id,academic_record_id,ended_at", "id"),
            ("faculty_roots", "id,scope_id,parser_profile_id,active", "id"),
            ("parser_profile_scopes", "profile_id,scope_id,profile_digest", "profile_id,scope_id"),
            ("academic_policies", "id,version,first_year,last_year,rules,activated_at", "id"),
        )
        identity_and_governance = (
            ("student_accounts", "id,phone,password_hash", "id"),
            ("telegram_bindings", "account_id,telegram_id", "account_id"),
            ("telegram_admins", "telegram_id,role,scopes,active", "telegram_id"),
            ("recovery_approvers", "telegram_id,active,qualified_at", "telegram_id"),
            ("assessment_enrollments", "scope_id,academic_record_id,evidence_ref", "scope_id,academic_record_id"),
            ("year_end_inputs", "academic_record_id,academic_year_id,study_year_id,completeness_ref",
                                "academic_record_id,academic_year_id"),
            ("carried_course_overrides", "id,academic_record_id,academic_year_id,course_id,policy_id,is_carried", "id"),
        )
        delivery_and_sources = (
            ("publication_versions", "scope_id,version,job_id,fingerprint,committed_at", "scope_id,version"),
            ("source_revisions", "id,file_id,digest,byte_size,snapshot_ref,snapshot_deleted_at", "id"),
            ("drive_files", "id,provider_id,root_id,scope_id,parent_id,availability", "id"),
            ("source_metadata_observations", "id,file_id,revision_id,provider_version,modified_at,created_at,discovery_order", "id"),
            ("processing_jobs", "id,scope_id,revision_id,observation_id,expected_version,state,attempt,sequence,reason", "id"),
            ("processing_attempts", "job_id,attempt,state,last_sequence,manifest_digest,terminal_at", "job_id,attempt"),
            ("processing_artifacts", "job_id,attempt,digest,source_digest,expires_at,deleted_at", "job_id,attempt,digest"),
            ("outbox_events", "id,type,effect_key,payload,available_at,delivered_at,failure_count,blocked_at", "id"),
            ("consumer_receipts", "event_id,consumer,processed_at", "event_id,consumer"),
            ("notification_attempts", "id,event_id,telegram_id,state,attempt_kind,updated_at", "id"),
            ("student_reports", "id,account_id,scope_id,target_chat,state,attempts,updated_at", "id"),
            ("telegram_updates", "update_id,payload,completed_at", "update_id"),
            ("password_reset_requests", "id,encrypted_phone,requested_at,settled_at", "id"),
            ("retired_yearly_exam_identities", "academic_year_id,exam_number,canonical_record_id,evidence_ref",
                                               "academic_year_id,exam_number"),
            ("guide_assessment_sources", "assessment_scope_id,material_id,syllabus_section,approved_by,evidence_ref",
                                         "assessment_scope_id,material_id"),
            ("contributions", "id,account_id,course_id,academic_year_id,category,state,material_id,preview_digest,"
                              "scanner_state,scanner_digest", "id"),
        )
        enrollment_history = (
            ("assessment_enrollment_snapshots", "scope_id,version,snapshot_digest,evidence_ref,student_count,accepted_at",
                                                "scope_id,version"),
        )
        password_recovery = (
            ("password_reset_requests", "id,requested_telegram_id", "id"),
            ("password_reset_deliveries", "request_id,account_id,telegram_id,challenge_digest,state,created_at,updated_at", "request_id"),
        )
        evaluation_progress = (("outbox_events", "id,evaluation_offset", "id"),)
        catalogue_and_source_approvals = (
            ("departments", "code,name", "code"),
            ("academic_years", "id,start_year,label", "id"),
            ("exam_sessions", "id,academic_year_id,label,official_order", "id"),
            ("courses", "id,code,name,original_study_year_id", "id"),
            ("course_aliases", "course_id,normalized_alias", "course_id,normalized_alias"),
            ("course_offerings", "course_id,academic_year_id", "course_id,academic_year_id"),
            ("curriculum_courses", "course_id,department_code,semester,evidence_ref", "course_id,department_code"),
            ("assessment_slots", "course_id,academic_year_id,exam_session_id", "course_id,academic_year_id,exam_session_id"),
            ("publication_scopes", "id,course_id,academic_year_id,exam_session_id,state,committed_at", "id"),
            ("academic_records", "id,official_name,normalized_name,university_id,department_code,provenance", "id"),
            ("yearly_exam_identities", "academic_year_id,exam_number,evidence_ref,verified_at,roster_name_key",
                                       "academic_year_id,exam_number"),
            ("parser_profiles", "id,schema,evidence_ref,approved_at", "id"),
            ("faculty_roots", "id,academic_year_id,provider_drive_id,evidence_ref,approved_at", "id"),
            ("teaching_roots", "root_id,course_id,category,rights_ref", "root_id"),
            ("faculty_material_jobs", "observation_id,state,attempts,next_attempt_at,lease_until,reason", "observation_id"),
            ("educational_materials", "id,course_id,academic_year_id,source_revision_id,source_class,category,title,"
                                      "search_title,rights_ref,attribution,byte_size,excerpt,ai_approved_at,published_at", "id"),
            ("course_resources", "id,course_id,kind,title,description,url,approval_ref,approved_by,approved_at,"
                                 "software_platform,software_version,software_requirements", "id"),
            ("study_tips", "id,account_id,course_id,academic_year_id,title,body,rights_ref,reviewed_by,review_ref,published_at", "id"),
        )
        recovery_approvals = (
            ("record_claims", "id,account_id,record_id,created_at,state", "id"),
            ("recovery_approvers", "telegram_id,evidence_ref", "telegram_id"),
            ("admin_recoveries", "id,old_telegram_id,new_telegram_id,evidence_ref,expires_at,applied_at", "id"),
            ("admin_recovery_approvals", "recovery_id,approver_id,approved_at", "recovery_id,approver_id"),
            ("recovery_decision_evidence", "audit_id,action,actor_id,subject_ref,evidence_ref,recorded_at", "audit_id"),
        )
        with_evaluation_progress = (
            current + identity_and_governance + delivery_and_sources + enrollment_history + password_recovery + evaluation_progress
        )
        with_catalogue = with_evaluation_progress + catalogue_and_source_approvals + recovery_approvals
        managed_copy_locations = (("managed_copies", "id,folder_id", "id"),)
        with_copy_locations = with_catalogue + managed_copy_locations
        ingestion_and_identity = (
            ("processing_row_evidence", "job_id,attempt,evidence_key,row_ref,academic_record_id,disposition,retained_revision_id,resolution",
             "job_id,attempt,evidence_key"),
            ("official_identity_intents", "observation_id,row_ref,exam_number,university_id,evidence_ref,evidence_origin,consumed_at,academic_record_id",
             "observation_id,row_ref"),
            ("yearly_exam_identities", "academic_year_id,exam_number,evidence_origin", "academic_year_id,exam_number"),
        )
        policy_governance = (
            ("academic_policies", "id,citation,effective_from,effective_to,departments,study_years,precedence,"
                                  "retroactive,retroactivity_authority_ref,supersedes_policy_id,superseded_at,"
                                  "superseded_by,rolled_back_at", "id"),
            ("academic_policy_events", "id,policy_id,related_policy_id,event_type,actor,authority_ref,"
                                       "prior_authority_ref,retroactivity_authority_ref,reason", "id"),
            ("promotion_limit_overrides", "id,academic_year_id,policy_id,prior_limit,override_limit,study_years,"
                                          "departments,signer,reason,evidence_ref,retroactive,retroactivity_authority_ref,"
                                          "revoked_at", "id"),
        )
        s10_resources_and_attribution = (
            ("contributions", "id,attribution_consent", "id"),
            ("course_resources", "id,account_id,state,setup_steps,software_attachment_id,zanqa_section,"
                                 "revision_day,reviewed_by,academic_year_id", "id"),
        )
        u11_durable_evidence = (
            ("processing_row_evidence", "job_id,attempt,evidence_key,reason_code,retained_row_ref,retained_publication_version",
             "job_id,attempt,evidence_key"),
            ("academic_policies", "id,decree_text", "id"),
        )
        protected = {
            1: legacy,
            2: current,
            3: current + identity_and_governance,
            4: current + identity_and_governance + delivery_and_sources,
            5: current + identity_and_governance + delivery_and_sources + enrollment_history,
            6: current + identity_and_governance + delivery_and_sources + enrollment_history + password_recovery,
            7: with_evaluation_progress,
            8: with_catalogue,
            9: with_copy_locations,
            10: with_copy_locations + ingestion_and_identity,
            11: with_copy_locations + ingestion_and_identity + policy_governance,
            12: with_copy_locations + ingestion_and_identity + policy_governance + s10_resources_and_attribution + u11_durable_evidence,
        }[version]
        for table, fields, order in protected:
            fingerprint.update((table + "\n").encode())
            for row in iter_rows(f"SELECT {fields} FROM faheem_mvp.{table} ORDER BY {order}"):
                fingerprint.update((encoded(row) + "\n").encode())
    value = fingerprint.hexdigest()
    signed = value if version == 1 else f"{version}:{value}"
    return {"version": version, "fingerprint": value, "signature": hmac.digest(key.encode(), signed.encode(), "sha256").hex()}


def verify_checkpoint(expected):
    if (not isinstance(expected, dict) or type(expected.get("version")) is not int
            or expected["version"] not in CHECKPOINT_VERSIONS):
        return False
    actual = checkpoint(expected["version"])
    return expected.get("version") == actual["version"] and all(
        isinstance(expected.get(key), str) and hmac.compare_digest(actual[key], expected[key])
        for key in ("fingerprint", "signature")
    )
