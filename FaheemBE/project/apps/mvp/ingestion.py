import base64
import hmac
import json
import logging
import random
from datetime import timedelta
from uuid import uuid4

import httpx
from cryptography.fernet import InvalidToken
from django.db import DatabaseError, transaction
from django.utils.timezone import now

from .drive import DriveError, GoogleDrive, change_availability, check_placement, missing_availability, reconsider_missing
from .parser_scope import approved_profile, profile_digest, verified_context
from .publication import emit, manifest_matches, publish_marks, source_priority
from .service_auth import request_json
from .storage import ensure_marks_copy
from .support import Rejected, config, digest, encoded, execute, insert, json_value, one, private_path, query, recovery_held, store_private, seal, unseal


LOG = logging.getLogger(__name__)
_ACTIVE = {"queued", "running", "waiting_source", "extracting"}
IMPORT_AGING_LIMIT = timedelta(minutes=15)


def official_work_pending():
    return config("official_ingestion") and bool(one("""
        SELECT 1 FROM faheem_mvp.processing_jobs
        WHERE state='running' OR (state IN ('queued','waiting_source','extracting')
            AND (next_attempt_at IS NULL OR next_attempt_at<=statement_timestamp()))
        LIMIT 1
    """))


def _delayed(job):
    return any(job[key] and job[key] > now() for key in ("lease_until", "next_attempt_at"))


@transaction.atomic
def prepare_marks(scope_id):
    scope = one("SELECT * FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (scope_id,))
    source = source_priority(scope_id)
    if not scope or not source or not source["revision_id"] or source["availability"] != "available":
        return None
    existing = one("""
        SELECT * FROM faheem_mvp.processing_jobs WHERE observation_id=%s ORDER BY expected_version DESC LIMIT 1
    """, (source["id"],))
    if existing:
        state, version = existing["state"], existing["expected_version"]
        if state == "published" and version + 1 == scope["version"]:
            return None
        if version == scope["version"]:
            if state == "superseded":
                execute("""
                    UPDATE faheem_mvp.processing_jobs SET state='queued',reason=NULL,attempt=attempt+1,sequence=0,
                    updated_at=now(),lease_until=NULL,next_attempt_at=NULL WHERE id=%s
                """, (existing["id"],))
                insert("processing_attempts", {"job_id": existing["id"], "attempt": existing["attempt"] + 1, "state": "queued"})
                return existing["id"]
            return existing["id"] if state in _ACTIVE and not _delayed(existing) else None
    job_id = insert("processing_jobs", {
        "id": uuid4(), "scope_id": scope_id, "revision_id": source["revision_id"],
        "observation_id": source["id"], "expected_version": scope["version"],
        "parser_profile_id": source["parser_profile_id"],
    }, returning="id")
    insert("processing_attempts", {"job_id": job_id, "attempt": 1, "state": "queued"})
    if scope["version"] == 0:
        execute("UPDATE faheem_mvp.publication_scopes SET state='pending' WHERE id=%s", (scope_id,))
    return job_id


@transaction.atomic
def _reserve(job_id):
    job = one("SELECT * FROM faheem_mvp.processing_jobs WHERE id=%s FOR UPDATE", (job_id,))
    if not job or job["state"] not in _ACTIVE or _delayed(job):
        return None
    attempt_row = one("SELECT remote_accepted_at FROM faheem_mvp.processing_attempts WHERE job_id=%s AND attempt=%s",
                      (job_id, job["attempt"]))
    resumed_extracting = (job["state"] == "extracting" and job["lease_until"] is None
                          and attempt_row is not None and attempt_row["remote_accepted_at"] is not None)
    if job["state"] != "queued" and not resumed_extracting:
        execute("""
            UPDATE faheem_mvp.processing_attempts SET state='interrupted',reason='LEASE_EXPIRED',terminal_at=now()
            WHERE job_id=%s AND attempt=%s AND terminal_at IS NULL
        """, (job_id, job["attempt"]))
        job["attempt"] += 1
        insert("processing_attempts", {"job_id": job_id, "attempt": job["attempt"], "state": "running"})
    execute("""
        UPDATE faheem_mvp.processing_jobs SET attempt=%s,state='running',sequence=GREATEST(sequence,1),
        lease_until=now()+interval '180 seconds',next_attempt_at=NULL,updated_at=now() WHERE id=%s
    """, (job["attempt"], job_id))
    execute("""
        UPDATE faheem_mvp.processing_attempts
        SET last_sequence=GREATEST(last_sequence,1),state='running',started_at=COALESCE(started_at,now())
        WHERE job_id=%s AND attempt=%s
    """, (job_id, job["attempt"]))
    return job


@transaction.atomic
def _yield_extract(job, *, delay_seconds=2):
    """Release the worker cleanly while awaiting Q197 asynchronous extraction completion."""
    execute("""
        UPDATE faheem_mvp.processing_jobs SET state='extracting',lease_until=NULL,
            next_attempt_at=%s,updated_at=now()
        WHERE id=%s AND state='running' AND attempt=%s
    """, (now() + timedelta(seconds=delay_seconds), job["id"], job["attempt"]))


@transaction.atomic
def _retry(job, reason):
    current = one("""
        SELECT failure_count FROM faheem_mvp.processing_jobs WHERE id=%s AND attempt=%s AND state='running' FOR UPDATE
    """, (job["id"], job["attempt"]))
    if not current:
        return
    count = current["failure_count"] + 1
    deadline = now() + timedelta(seconds=min(900, 15 * 2 ** min(6, count - 1) + random.randint(0, 10)))
    execute("""
        UPDATE faheem_mvp.processing_jobs SET state='waiting_source',failure_count=%s,lease_until=NULL,
        next_attempt_at=%s,reason=%s,updated_at=now() WHERE id=%s
    """, (count, deadline, reason, job["id"]))
    execute("""
        UPDATE faheem_mvp.processing_attempts SET state='retry_scheduled',reason=%s,terminal_at=now()
        WHERE job_id=%s AND attempt=%s AND terminal_at IS NULL
    """, (reason, job["id"], job["attempt"]))
    if count == 5:
        emit("AdministrativeNotificationRequired", f"processing-delayed:{job['id']}",
             {"code": "PROCESSING_DELAYED", "operation_id": job["id"]},
             now() + timedelta(minutes=config("alert_window_minutes")))
    LOG.warning("Marks processing retry for operation %s, attempt %s", job["id"], count)


def artifact_path(job, attempt, checksum):
    return private_path("manifests", job, attempt, checksum + ".json.enc")


@transaction.atomic
def accept_artifact(job, source_checksum, body, *, expected_profile_digest=None, expected_correlation=None):
    if len(body) > config("pdf_limit"):
        raise ValueError("MANIFEST_LIMIT_EXCEEDED")
    manifest = json.loads(body)
    if not manifest_matches(job, manifest) or manifest.get("pdf_digest") != source_checksum:
        raise ValueError("MANIFEST_SOURCE_MISMATCH")
    if (expected_profile_digest is not None and manifest.get("profile_digest") is not None
            and not hmac.compare_digest(str(manifest["profile_digest"]), expected_profile_digest)):
        raise ValueError("MANIFEST_PROFILE_MISMATCH")
    if (expected_correlation is not None and manifest.get("correlation_id") is not None
            and manifest["correlation_id"] != expected_correlation):
        raise ValueError("MANIFEST_CORRELATION_MISMATCH")
    checksum = digest(body)
    current = one("SELECT attempt FROM faheem_mvp.processing_jobs WHERE id=%s FOR UPDATE", (job["id"],))
    attempt = one("SELECT terminal_at FROM faheem_mvp.processing_attempts WHERE job_id=%s AND attempt=%s", (job["id"], job["attempt"]))
    if current["attempt"] != job["attempt"] or attempt["terminal_at"] is not None:
        raise ValueError("MANIFEST_ATTEMPT_STALE")
    path = artifact_path(job["id"], job["attempt"], checksum)
    prior = one("SELECT deleted_at FROM faheem_mvp.processing_artifacts WHERE job_id=%s AND attempt=%s AND digest=%s",
                (job["id"], job["attempt"], checksum))
    if prior:
        if prior["deleted_at"] or not path.exists():
            raise ValueError("MANIFEST_ARTIFACT_EXPIRED")
    else:
        store_private(path, seal(body).encode("ascii"))
        insert("processing_artifacts", {"job_id": job["id"], "attempt": job["attempt"], "digest": checksum,
            "source_digest": source_checksum, "schema_version": "1.0", "expires_at": now() + timedelta(minutes=30)})
    try:
        verified = unseal(path.read_bytes())
    except InvalidToken as exc:
        raise ValueError("MANIFEST_ENCRYPTION_INVALID") from exc
    if not hmac.compare_digest(checksum, digest(verified)):
        raise ValueError("MANIFEST_DIGEST_MISMATCH")
    return manifest, checksum


def _reusable_artifact(job, source_checksum):
    if job["state"] not in {"running", "waiting_source"} or job["attempt"] <= 1:
        return None
    prior = one("""
        SELECT attempt,digest FROM faheem_mvp.processing_artifacts
        WHERE job_id=%s AND attempt<%s AND source_digest=%s AND deleted_at IS NULL AND expires_at>now()
        ORDER BY attempt DESC,expires_at DESC LIMIT 1
    """, (job["id"], job["attempt"], source_checksum))
    if not prior:
        return None
    try:
        raw = unseal(artifact_path(job["id"], prior["attempt"], prior["digest"]).read_bytes())
        manifest = json.loads(raw)
    except (OSError, ValueError, InvalidToken):
        return None
    if not (hmac.compare_digest(digest(raw), prior["digest"])
            and manifest_matches({**job, "attempt": prior["attempt"]}, manifest)
            and manifest.get("pdf_digest") == source_checksum):
        return None
    manifest["attempt"] = job["attempt"]
    manifest["origin_attempt"] = prior["attempt"]
    return encoded(manifest).encode()


def _eligible(drive, file, observation):
    root = one("SELECT * FROM faheem_mvp.faculty_roots WHERE id=%s AND active", (file["root_id"],))
    if not root:
        return False
    data = drive.metadata(file["provider_id"])
    if not data:
        change_availability(file, missing_availability(drive, file["provider_id"]))
        return False
    if (data.get("trashed") or data.get("mimeType") != "application/pdf"
            or (root["provider_drive_id"] and data.get("driveId") != root["provider_drive_id"])
            or not check_placement(drive, file["root_id"], data)):
        reconsider_missing(drive, root, file, metadata=data)
        return False
    return str(observation["provider_version"]) == str(data.get("version"))


@transaction.atomic
def _progress(job, sequence):
    if execute("""
        UPDATE faheem_mvp.processing_jobs SET sequence=%s
        WHERE id=%s AND state='running' AND attempt=%s AND sequence<%s
    """, (sequence, job["id"], job["attempt"], sequence)):
        execute("""
            UPDATE faheem_mvp.processing_attempts SET last_sequence=%s WHERE job_id=%s AND attempt=%s AND terminal_at IS NULL
        """, (sequence, job["id"], job["attempt"]))


@transaction.atomic
def _finish_attempt(job, reason, *, state="blocked", summary=None):
    if execute("""
        UPDATE faheem_mvp.processing_jobs SET state=%s,reason=%s,summary=COALESCE(%s,summary),
            lease_until=NULL,next_attempt_at=NULL,updated_at=now()
        WHERE id=%s AND state='running' AND attempt=%s
    """, (state, reason, json_value(summary) if isinstance(summary, dict) else None, job["id"], job["attempt"])):
        execute("""
            UPDATE faheem_mvp.processing_attempts SET state=%s,reason=%s,terminal_at=now()
            WHERE job_id=%s AND attempt=%s AND terminal_at IS NULL
        """, (state, reason, job["id"], job["attempt"]))
        if state == "blocked":
            emit("AdministrativeNotificationRequired", f"processing-blocked:{job['id']}:{job['attempt']}",
                 {"code": "PROCESSING_BLOCKED", "operation_id": job["id"]})


def _known_candidates_unchanged(drive, job, selected_file):
    competitors = query("""
        SELECT f.id,f.scope_id,f.provider_id,f.availability,o.provider_version FROM faheem_mvp.drive_files f
        JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id AND root.active
        JOIN LATERAL (SELECT provider_version FROM faheem_mvp.source_metadata_observations WHERE file_id=f.id
                      ORDER BY provider_version DESC LIMIT 1) o ON true
        WHERE f.scope_id=%s AND f.id<>%s AND f.availability IN ('available','unavailable')
    """, (job["scope_id"], selected_file))
    for competitor in competitors:
        metadata = drive.metadata(competitor["provider_id"])
        if not metadata:
            state = missing_availability(drive, competitor["provider_id"])
            if state == "deleted":
                change_availability(competitor, "deleted")
                continue
            if competitor["availability"] == "unavailable":
                continue
            change_availability(competitor, "unavailable")
            return False
        if metadata.get("trashed"):
            change_availability(competitor, "deleted")
            continue
        if competitor["availability"] == "unavailable" or str(metadata.get("version")) != str(competitor["provider_version"]):
            return False
    return True


def _remote_extract(job, revision, profile, expected_profile_digest, pdf):
    attempt_row = one("SELECT * FROM faheem_mvp.processing_attempts WHERE job_id=%s AND attempt=%s",
                      (job["id"], job["attempt"]))
    corr = (attempt_row["correlation_id"] if attempt_row and attempt_row["correlation_id"]
            else f"{job['id']}:{job['attempt']}:{revision['digest'][:16]}")

    def valid(data):
        return (isinstance(data, dict) and data.get("schema_version") == "1.0"
                and data.get("job_id") == job["id"] and data.get("attempt") == job["attempt"]
                and data.get("correlation_id") == corr
                and data.get("status") in {"accepted", "running", "completed", "failed"})

    if not attempt_row or attempt_row["remote_accepted_at"] is None:
        response = request_json(
            config("ingestion_url"), "/v1/extract/jobs", config("ingestion_token"),
            {"schema_version": "1.0", "job_id": job["id"], "attempt": job["attempt"], "correlation_id": corr,
             "revision_id": revision["id"], "profile_id": job["parser_profile_id"],
             "profile_digest": expected_profile_digest, "profile": profile,
             "pdf_digest": revision["digest"], "pdf": base64.b64encode(pdf).decode("ascii")},
            timeout=httpx.Timeout(20, connect=3),
        )
        if response.status_code in (400, 413, 422):
            return "blocked", "EXTRACTION_INPUT_INVALID", corr
        if response.status_code == 409:
            return "blocked", "EXTRACTION_JOB_CONFLICT", corr
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError:
            return "blocked", "EXTRACTION_RESPONSE_UNVERIFIED", corr
        if not valid(data):
            return "blocked", "EXTRACTION_RESPONSE_UNVERIFIED", corr
        execute("""
            UPDATE faheem_mvp.processing_attempts SET correlation_id=%s,remote_accepted_at=now()
            WHERE job_id=%s AND attempt=%s
        """, (corr, job["id"], job["attempt"]))
        if data["status"] in {"accepted", "running"}:
            return "yield", None, corr
    else:
        response = request_json(
            config("ingestion_url"), "/v1/extract/status", config("ingestion_token"),
            {"schema_version": "1.0", "job_id": job["id"], "attempt": job["attempt"], "correlation_id": corr},
            timeout=httpx.Timeout(10, connect=3),
        )
        if response.status_code == 404:
            execute("""
                UPDATE faheem_mvp.processing_attempts SET remote_accepted_at=NULL,correlation_id=NULL
                WHERE job_id=%s AND attempt=%s
            """, (job["id"], job["attempt"]))
            return "retry", "EXTRACTION_STATUS_LOST", corr
        if response.status_code == 409:
            return "blocked", "EXTRACTION_JOB_CONFLICT", corr
        if response.status_code in (400, 422):
            return "blocked", "EXTRACTION_INPUT_INVALID", corr
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError:
            return "blocked", "EXTRACTION_RESPONSE_UNVERIFIED", corr
        if not valid(data):
            return "blocked", "EXTRACTION_RESPONSE_UNVERIFIED", corr

    if data["status"] in {"accepted", "running"}:
        return "yield", None, corr
    if data["status"] == "failed":
        code = data.get("error_code") if isinstance(data.get("error_code"), str) else "EXTRACTION_INPUT_INVALID"
        summary = data.get("document_summary") if isinstance(data.get("document_summary"), dict) else None
        return "blocked", (code, summary), corr

    ref, expected_digest = data.get("artifact_ref"), data.get("artifact_digest")
    if (not isinstance(ref, str) or not 1 <= len(ref) <= 128
            or not isinstance(expected_digest, str) or len(expected_digest) != 64):
        return "blocked", "EXTRACTION_RESPONSE_UNVERIFIED", corr
    execute("""
        UPDATE faheem_mvp.processing_attempts SET remote_artifact_ref=%s,remote_artifact_digest=%s
        WHERE job_id=%s AND attempt=%s
    """, (ref, expected_digest, job["id"], job["attempt"]))
    artifact_response = request_json(
        config("ingestion_url"), "/v1/extract/artifact", config("ingestion_token"),
        {"schema_version": "1.0", "job_id": job["id"], "attempt": job["attempt"], "correlation_id": corr,
         "artifact_ref": ref, "artifact_digest": expected_digest},
        timeout=httpx.Timeout(15, connect=3),
    )
    if artifact_response.status_code in (404, 409):
        execute("""
            UPDATE faheem_mvp.processing_attempts
            SET remote_accepted_at=NULL,remote_artifact_ref=NULL,remote_artifact_digest=NULL
            WHERE job_id=%s AND attempt=%s
        """, (job["id"], job["attempt"]))
        return "retry", "EXTRACTION_ARTIFACT_UNAVAILABLE", corr
    if artifact_response.status_code in (400, 422):
        return "blocked", "EXTRACTION_INPUT_INVALID", corr
    artifact_response.raise_for_status()
    if not hmac.compare_digest(expected_digest, digest(artifact_response.content)):
        return "blocked", "MANIFEST_UNVERIFIED", corr
    return "ready", artifact_response.content, corr


def _extract(job, drive):
    if not config("ingestion_token"):
        return "INGESTION_UNCONFIGURED"
    revision = one("SELECT * FROM faheem_mvp.source_revisions WHERE id=%s", (job["revision_id"],))
    file = one("SELECT * FROM faheem_mvp.drive_files WHERE id=%s", (revision["file_id"],))
    observation = one("SELECT * FROM faheem_mvp.source_metadata_observations WHERE id=%s", (job["observation_id"],))
    try:
        profile, _ = approved_profile(job)
    except Rejected as error:
        return _finish_attempt(job, error.code)
    if not _eligible(drive, file, observation):
        return "SOURCE_NOT_READY"
    path = private_path("snapshots", revision["snapshot_ref"] + ".pdf")
    restore_snapshot = revision["snapshot_deleted_at"] is not None
    if not restore_snapshot:
        try:
            pdf = path.read_bytes()
        except FileNotFoundError:
            restore_snapshot = True
    if restore_snapshot:
        pdf = drive.bytes(file["provider_id"])
    if len(pdf) != revision["byte_size"] or not hmac.compare_digest(revision["digest"], digest(pdf)):
        return _finish_attempt(job, "SNAPSHOT_INTEGRITY_FAILED")
    if restore_snapshot:
        store_private(path, pdf)
        execute("UPDATE faheem_mvp.source_revisions SET snapshot_deleted_at=NULL WHERE id=%s", (revision["id"],))
    body = _reusable_artifact(job, revision["digest"])
    expected_profile_digest = profile_digest(profile)
    expected_correlation = None
    if body is None:
        try:
            outcome, payload, expected_correlation = _remote_extract(job, revision, profile, expected_profile_digest, pdf)
        except ValueError:
            return _finish_attempt(job, "EXTRACTION_RESPONSE_UNVERIFIED")
        if outcome == "yield":
            _yield_extract(job)
            return None
        if outcome == "retry":
            return payload
        if outcome == "blocked":
            if isinstance(payload, tuple):
                return _finish_attempt(job, payload[0], summary=payload[1])
            return _finish_attempt(job, payload)
        body = payload
    try:
        manifest, checksum = accept_artifact(
            job, revision["digest"], body,
            expected_profile_digest=expected_profile_digest, expected_correlation=expected_correlation,
        )
    except ValueError:
        return _finish_attempt(job, "MANIFEST_UNVERIFIED")
    _progress(job, 2)
    _progress(job, 3)
    try:
        context_valid = verified_context(job, manifest)
    except Rejected:
        context_valid = False
    if context_valid and not ensure_marks_copy(job, revision, pdf, drive):
        return "MANAGED_COPY_NOT_READY"
    _progress(job, 4)
    if recovery_held() or not _eligible(drive, file, observation) or not _known_candidates_unchanged(drive, job, file["id"]):
        return "SOURCE_RECHECK_REQUIRED"
    try:
        outcome = publish_marks(job["id"], job["attempt"], manifest, checksum)
    except DatabaseError:
        return "PUBLICATION_COMMIT_FAILED"
    if outcome == "waiting_source":
        return "SOURCE_RECHECK_REQUIRED"


def process_marks(job_id, drive=None):
    if recovery_held() or not config("official_ingestion"):
        return
    job = _reserve(job_id)
    if not job:
        return
    try:
        scope = one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (job["scope_id"],))
        preferred = source_priority(job["scope_id"])
        if scope["version"] != job["expected_version"] or (preferred and preferred["id"] != job["observation_id"]):
            return _finish_attempt(job, "SOURCE_OR_VERSION_SUPERSEDED", state="superseded")
        if not preferred:
            return _retry(job, "SOURCE_NOT_READY")
        if reason := _extract(job, drive or GoogleDrive()):
            _retry(job, reason)
    except DriveError:
        _retry(job, "DRIVE_PROVIDER_UNAVAILABLE")
    except httpx.HTTPError:
        _retry(job, "SERVICE_REQUEST_FAILED")
    except Exception:
        # Provider failures can contain credentials or PDF contents.
        _retry(job, "PROCESSING_RETRY")
