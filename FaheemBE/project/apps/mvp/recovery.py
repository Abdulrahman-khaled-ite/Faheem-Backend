import hashlib
import hmac

import httpx
from django.db import transaction
from redis import RedisError

from .academic import EVALUATION_BATCH_SIZE, refresh_evaluations
from .drive import GoogleDrive
from .ingestion import artifact_path
from .operations import CURRENT_CHECKPOINT_VERSION, checkpoint, queue_connection, queue_key, verify_checkpoint
from .support import execute, private_path, query, recovery_held, require


def _restored_snapshots():
    rows = query("""
        SELECT DISTINCT r.id,r.snapshot_ref,r.byte_size,r.digest,r.snapshot_deleted_at
        FROM faheem_mvp.source_revisions r
        WHERE EXISTS (SELECT 1 FROM faheem_mvp.current_grades g WHERE g.source_revision_id=r.id)
           OR EXISTS (SELECT 1 FROM faheem_mvp.processing_jobs j WHERE j.revision_id=r.id
                      AND j.state IN ('queued','running','paused','waiting_source','extracting'))
           OR EXISTS (
               SELECT 1 FROM faheem_mvp.faculty_material_jobs j
               JOIN faheem_mvp.source_metadata_observations o ON o.id=j.observation_id
               JOIN faheem_mvp.drive_files f ON f.id=o.file_id
               JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id
               JOIN faheem_mvp.teaching_roots t ON t.root_id=root.id
               WHERE o.revision_id=r.id AND j.state IN ('queued','running') AND root.active
                 AND f.availability IN ('available','unavailable')
                 AND o.provider_version=(SELECT max(latest.provider_version)
                     FROM faheem_mvp.source_metadata_observations latest WHERE latest.file_id=f.id)
           )
        ORDER BY r.id
    """)
    for row in rows:
        require(not row["snapshot_deleted_at"], 409, "RESTORE_REQUIRED_SNAPSHOT_DELETED")
        try:
            path = private_path("snapshots", row["snapshot_ref"] + ".pdf")
            with path.open("rb") as artifact:
                exists = path.stat().st_size == row["byte_size"]
                valid = exists and hmac.compare_digest(hashlib.file_digest(artifact, "sha256").hexdigest(), row["digest"])
        except OSError:
            valid = False
        require(valid, 409, "RESTORE_REQUIRED_SNAPSHOT_MISMATCH")
    return len(rows)


def _managed_copies(drive):
    copies = query("""
        SELECT m.provider_id,r.digest,r.byte_size,y.start_year
        FROM faheem_mvp.managed_copies m JOIN faheem_mvp.source_revisions r ON r.id=m.revision_id
        JOIN faheem_mvp.drive_files f ON f.id=r.file_id JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id
        JOIN faheem_mvp.academic_years y ON y.id=root.academic_year_id WHERE m.revoked_at IS NULL
        UNION ALL
        SELECT m.provider_id,m.digest,m.byte_size,NULL
        FROM faheem_mvp.educational_materials m WHERE m.withdrawn_at IS NULL AND NOT EXISTS (
            SELECT 1 FROM faheem_mvp.source_revisions r JOIN faheem_mvp.drive_files f ON f.id=r.file_id
            JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id WHERE r.id=m.source_revision_id
            AND (NOT root.active OR f.availability IN ('deleted','withdrawn')))
    """)
    tombstones = query("""
        SELECT provider_id FROM faheem_mvp.managed_copies WHERE deletion_verified_at IS NOT NULL
        UNION SELECT provider_id FROM faheem_mvp.educational_materials WHERE deletion_verified_at IS NOT NULL
        UNION SELECT provider_id FROM faheem_mvp.retired_managed_files WHERE deletion_verified_at IS NOT NULL
    """)
    drive = drive or GoogleDrive()
    try:
        for copy in copies:
            require(drive.verified_copy(copy["provider_id"], copy["digest"], copy["byte_size"], year=copy["start_year"]),
                    409, "RESTORE_MANAGED_COPY_UNVERIFIED")
        for copy in tombstones:
            require(drive.managed_copy_absent(copy["provider_id"]), 409, "RESTORE_DELETED_COPY_PRESENT_OR_UNVERIFIED")
    except (httpx.HTTPError, RuntimeError, ValueError):
        require(False, 503, "RESTORE_STORAGE_UNAVAILABLE")
    return len(copies), len(tombstones)


def _purge_tombstoned_files():
    paths = [private_path("snapshots", row["snapshot_ref"] + ".pdf") for row in query("""
        SELECT snapshot_ref FROM faheem_mvp.source_revisions WHERE snapshot_deleted_at IS NOT NULL
    """)]
    paths.extend(artifact_path(row["job_id"], row["attempt"], row["digest"]) for row in query("""
        SELECT job_id,attempt,digest FROM faheem_mvp.processing_artifacts WHERE deleted_at IS NOT NULL
    """))
    removed = 0
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            require(False, 503, "RESTORE_PRIVATE_TOMBSTONE_PURGE_FAILED")
        removed += 1
    return removed


def _empty_queue(queue):
    queue = queue or queue_connection()
    try:
        require(all(queue.llen(queue_key(kind)) == 0 for kind in ("marks", "guides")), 409, "RESTORE_QUEUE_NOT_EMPTY")
    except RedisError:
        require(False, 503, "RESTORE_QUEUE_UNAVAILABLE")


@transaction.atomic
def _rebuild_projections():
    execute("""
        INSERT INTO faheem_mvp.derived_academic_states (academic_record_id,input_revision)
        SELECT academic_record_id,1 FROM (
            SELECT academic_record_id FROM faheem_mvp.current_grades
            UNION SELECT academic_record_id FROM faheem_mvp.year_end_inputs
        ) AS active
        ON CONFLICT (academic_record_id) DO NOTHING
    """)
    execute("UPDATE faheem_mvp.derived_academic_states SET computed_revision=NULL")
    record_ids = [row["academic_record_id"] for row in query(
        "SELECT academic_record_id FROM faheem_mvp.derived_academic_states ORDER BY academic_record_id")]
    for start in range(0, len(record_ids), EVALUATION_BATCH_SIZE):
        refresh_evaluations(record_ids[start:start + EVALUATION_BATCH_SIZE])
    return len(record_ids)


def _settle_interrupted_deliveries():
    return sum(execute(f"""
        UPDATE faheem_mvp.{table} SET state='unknown',updated_at=now() WHERE state='sending'
    """) for table in ("notification_attempts", "student_reports", "password_reset_deliveries"))


def prepare_restore(expected, *, drive=None, queue=None):
    require(recovery_held(), 409, "RECOVERY_HOLD_REQUIRED")
    require(isinstance(expected, dict) and expected.get("version") == CURRENT_CHECKPOINT_VERSION and verify_checkpoint(expected),
            409, "RESTORE_CHECKPOINT_MISMATCH")
    _empty_queue(queue)
    snapshots = _restored_snapshots()
    copies, deleted_copies = _managed_copies(drive)
    projections = _rebuild_projections()
    require(recovery_held() and verify_checkpoint(expected), 409, "RESTORE_STATE_CHANGED")
    purged = _purge_tombstoned_files()
    with transaction.atomic():
        execute("DELETE FROM faheem_mvp.student_sessions")
        execute("""
            UPDATE faheem_mvp.identity_challenges SET consumed_at=now(),encrypted_nonce=NULL,verified_evidence=NULL
            WHERE consumed_at IS NULL
        """)
        revoked_claim_codes = sum(execute(f"""
            UPDATE faheem_mvp.{table} SET consumed_at=now() WHERE consumed_at IS NULL
        """) for table in ("record_claim_invitations", "claim_candidates"))
        reset_requests = execute("""
            UPDATE faheem_mvp.password_reset_requests SET encrypted_phone=NULL,settled_at=now() WHERE settled_at IS NULL
        """)
        revoked_callbacks = execute("DELETE FROM faheem_mvp.telegram_callbacks WHERE consumed_at IS NULL")
        interrupted = _settle_interrupted_deliveries()
    return {"checkpoint_verified": True, "private_snapshots": snapshots, "managed_copies": copies,
            "deleted_copies_verified_absent": deleted_copies, "restored_tombstones_purged": purged,
            "projections_rebuilt": projections, "interrupted_deliveries_marked_unknown": interrupted,
            "restored_claim_codes_revoked": revoked_claim_codes,
            "restored_callbacks_revoked": revoked_callbacks,
            "queued_reset_requests_discarded": reset_requests,
            "post_recovery_checkpoint": checkpoint(), "recovery_hold": True}
