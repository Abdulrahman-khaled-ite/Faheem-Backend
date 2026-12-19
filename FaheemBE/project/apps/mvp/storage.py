import hmac
from datetime import timedelta

import httpx
from django.db import transaction
from django.utils.timezone import now
from google.auth.exceptions import GoogleAuthError

from .drive import DriveError, GoogleDrive, check_placement, missing_availability
from .publication import emit
from .support import config, digest, execute, insert, one, private_path, query, recovery_held


def revision_bytes(drive, item):
    path = private_path("snapshots", item["snapshot_ref"] + ".pdf")
    if not item["snapshot_deleted_at"] and path.is_file():
        pdf = path.read_bytes()
        if len(pdf) == item["byte_size"] and hmac.compare_digest(item["digest"], digest(pdf)):
            return pdf
    if not item["active"] or item["availability"] != "available":
        return None
    metadata = drive.metadata(item["faculty_provider_id"])
    if (not metadata or metadata.get("trashed") or metadata.get("mimeType") != "application/pdf"
            or (item["provider_drive_id"] and metadata.get("driveId") != item["provider_drive_id"])
            or not check_placement(drive, item["root_id"], metadata)):
        return None
    pdf = drive.bytes(item["faculty_provider_id"])
    if len(pdf) == item["byte_size"] and hmac.compare_digest(item["digest"], digest(pdf)):
        return pdf
    return None


def _record_check(kind, item, state, provider):
    execute("""
        INSERT INTO faheem_mvp.managed_copy_checks (kind,reference,provider_id,state,checked_at)
        VALUES (%s,%s,%s,%s,statement_timestamp())
        ON CONFLICT (kind,reference) DO UPDATE SET provider_id=excluded.provider_id,state=excluded.state,
            checked_at=excluded.checked_at,download_check_requested_at=CASE
                WHEN managed_copy_checks.download_check_requested_at<=%s THEN NULL
                ELSE managed_copy_checks.download_check_requested_at END
    """, (kind, str(item["id"]), provider, state, item["download_check_requested_at"]))
    if state == "unavailable":
        emit("AdministrativeNotificationRequired", f"copy:{kind}:{item['id']}:{now().date()}", {
            "code": "MANAGED_COPY_UNAVAILABLE", "operation_id": item["id"],
        }, now() + timedelta(minutes=config("alert_window_minutes")))


def _marks_folder_id(year):
    """Return the configured Academic Year folder ID for marks copies, if valid."""
    mapping = config("managed_marks_year_folders")
    folder = mapping.get(str(year)) if isinstance(mapping, dict) and year is not None else None
    return folder if isinstance(folder, str) and folder else None


def replace_copy(drive, reference, prior, pdf, *, year=None):
    # Retrying after an unknown provider result must locate the same replacement.
    suffix = digest(prior)[:18]
    return drive.stage_copy(f"{reference}-{suffix}", pdf, year=year)


def ensure_marks_copy(job, revision, pdf, drive):
    prior = one("SELECT * FROM faheem_mvp.managed_copies WHERE revision_id=%s", (revision["id"],))
    year = one("""
        SELECT y.start_year FROM faheem_mvp.publication_scopes s
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id WHERE s.id=%s
    """, (job["scope_id"],))["start_year"]
    folder = _marks_folder_id(year)
    if prior and not prior["revoked_at"] and drive.verified_copy(
        prior["provider_id"], revision["digest"], revision["byte_size"], year=year,
    ):
        if folder and prior.get("folder_id") != folder:
            execute("UPDATE faheem_mvp.managed_copies SET folder_id=%s WHERE id=%s", (folder, prior["id"]))
        return True
    reference = f"{revision['snapshot_ref']}-{job['id']}-{job['attempt']}"
    provider = (replace_copy(drive, reference, prior["provider_id"], pdf, year=year) if prior
                else drive.stage_copy(reference, pdf, year=year))
    with transaction.atomic():
        scope = one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (job["scope_id"],))
        running = one("SELECT attempt,state FROM faheem_mvp.processing_jobs WHERE id=%s FOR UPDATE", (job["id"],))
        latest = one("SELECT * FROM faheem_mvp.managed_copies WHERE revision_id=%s FOR UPDATE", (revision["id"],))
        if (scope["version"] != job["expected_version"] or running["attempt"] != job["attempt"]
                or running["state"] != "running" or latest != prior):
            if not latest or latest["provider_id"] != provider:
                insert("retired_managed_files", {"provider_id": provider}, ignore=True)
            return False
        if prior:
            execute("""
                UPDATE faheem_mvp.managed_copies SET provider_id=%s,folder_id=COALESCE(%s,folder_id),
                    verified_at=now(),revoked_at=NULL,deletion_verified_at=NULL
                WHERE id=%s
            """, (provider, folder, prior["id"]))
            if prior["provider_id"] != provider:
                insert("retired_managed_files", {"provider_id": prior["provider_id"]}, ignore=True)
        else:
            insert("managed_copies", {
                "revision_id": revision["id"], "provider_id": provider, "folder_id": folder, "verified_at": now(),
            })
    return True


def _reconcile_copy(drive, kind, item, *, allow_repair):
    prior = item["provider_id"]
    state, provider = "unavailable", prior
    year = item["start_year"] if kind == "marks" else None
    check_media = kind == "material" and (item["download_check_requested_at"] is not None or item["copy_state"] == "unavailable")
    try:
        verified = drive.verified_copy(prior, item["digest"], item["byte_size"], year=year)
        if verified and check_media:
            body = drive.bytes(prior, managed=True)
            verified = len(body) == item["byte_size"] and hmac.compare_digest(item["digest"], digest(body))
        if verified:
            state = "verified"
        elif allow_repair and item["snapshot_ref"] and (
            kind == "marks" or (item["active"] and item["availability"] not in {"deleted", "withdrawn"})
        ):
            pdf = revision_bytes(drive, item)
            if pdf is not None:
                provider = replace_copy(drive, item["snapshot_ref"], prior, pdf, year=year)
                state = "repaired"
    except (GoogleAuthError, OSError, RuntimeError, ValueError, httpx.HTTPError):
        pass
    with transaction.atomic():
        table, revoked = ("managed_copies", "revoked_at") if kind == "marks" else ("educational_materials", "withdrawn_at")
        current = one(f"SELECT * FROM faheem_mvp.{table} WHERE id=%s FOR UPDATE", (item["id"],))
        if not current or current[revoked] or current["provider_id"] != prior:
            if provider != prior and (not current or current["provider_id"] != provider):
                insert("retired_managed_files", {"provider_id": provider}, ignore=True)
            return
        if provider != prior:
            execute(f"UPDATE faheem_mvp.{table} SET provider_id=%s WHERE id=%s", (provider, item["id"]))
            if kind == "marks":
                execute("""
                    UPDATE faheem_mvp.managed_copies SET folder_id=COALESCE(%s,folder_id),verified_at=now() WHERE id=%s
                """, (_marks_folder_id(year), item["id"]))
            insert("retired_managed_files", {"provider_id": prior}, ignore=True)
        elif kind == "marks" and state == "verified":
            folder = _marks_folder_id(year)
            if folder:
                execute("""
                    UPDATE faheem_mvp.managed_copies SET folder_id=%s
                    WHERE id=%s AND folder_id IS DISTINCT FROM %s
                """, (folder, item["id"], folder))
        _record_check(kind, item, state, provider)
    return state


def _managed_folders_to_audit():
    folders = []
    root = config("managed_drive_folder")
    if isinstance(root, str) and root.strip():
        folders.append((root.strip(), False))
    year_folders = config("managed_marks_year_folders")
    if isinstance(year_folders, dict):
        for folder_id in sorted({v.strip() for v in year_folders.values() if isinstance(v, str) and v.strip()}):
            if folder_id not in {f for f, _ in folders}:
                folders.append((folder_id, True))
    return folders


def _reconcile_managed_orphans(drive):
    """Identify orphan Faheem files on Managed Drive missing from DB and queue them for safe deletion."""
    retired = 0
    for folder_id, is_year_folder in _managed_folders_to_audit():
        try:
            listing = drive.list_managed_files(folder_id)
        except (DriveError, GoogleAuthError, OSError, ValueError, httpx.HTTPError):
            continue
        files = listing.get("files") if isinstance(listing, dict) else None
        if not isinstance(files, list):
            continue
        for item in files:
            pid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(pid, str) or not pid:
                continue
            if item.get("mimeType") == "application/vnd.google-apps.folder":
                continue
            app_props = item.get("appProperties") if isinstance(item.get("appProperties"), dict) else {}
            if not is_year_folder and "snapshot" not in app_props:
                continue
            referenced = one("""
                SELECT 1 FROM faheem_mvp.managed_copies WHERE provider_id=%s AND revoked_at IS NULL
                UNION ALL
                SELECT 1 FROM faheem_mvp.educational_materials WHERE provider_id=%s AND withdrawn_at IS NULL
                LIMIT 1
            """, (pid, pid))
            if not referenced:
                if insert("retired_managed_files", {"provider_id": pid}, ignore=True):
                    retired += 1
    return retired


def _reconcile_faculty_sources(drive):
    """Verify active Faculty Drive sources backing committed grades/materials and track availability drift."""
    checked = updated = 0
    rows = query("""
        SELECT DISTINCT f.id,f.provider_id,f.availability,f.root_id,root.provider_drive_id
        FROM faheem_mvp.drive_files f
        JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id AND root.active
        JOIN faheem_mvp.source_revisions r ON r.file_id=f.id
        WHERE f.availability IN ('available', 'unavailable')
          AND (
              EXISTS (SELECT 1 FROM faheem_mvp.current_grades g WHERE g.source_revision_id=r.id)
              OR EXISTS (SELECT 1 FROM faheem_mvp.educational_materials m
                         WHERE m.source_revision_id=r.id AND m.withdrawn_at IS NULL)
          )
        ORDER BY f.id LIMIT 25
    """)
    for row in rows:
        checked += 1
        try:
            meta = drive.metadata(row["provider_id"])
        except (DriveError, GoogleAuthError, OSError, ValueError, httpx.HTTPError):
            continue
        if meta is None:
            new_state = missing_availability(drive, row["provider_id"])
        elif not isinstance(meta, dict):
            continue
        elif meta.get("trashed"):
            new_state = "deleted"
        elif ((row["provider_drive_id"] and meta.get("driveId") != row["provider_drive_id"])
                or not check_placement(drive, row["root_id"], meta)):
            new_state = "unavailable"
        else:
            new_state = "available"
        if new_state != row["availability"]:
            execute("UPDATE faheem_mvp.drive_files SET availability=%s WHERE id=%s", (new_state, row["id"]))
            updated += 1
    return checked, updated


def reconcile_copies(drive=None):
    if recovery_held():
        return {"skipped": "recovery_hold"}
    drive = drive or GoogleDrive()
    marks = "JOIN faheem_mvp.source_revisions r ON r.id=m.revision_id WHERE m.revoked_at IS NULL"
    materials = """LEFT JOIN faheem_mvp.source_revisions r ON r.id=m.source_revision_id
        WHERE m.withdrawn_at IS NULL
          AND (r.id IS NULL OR (root.active AND f.availability NOT IN ('deleted', 'withdrawn')))"""
    publication = config("content_publication")
    summary = {
        "checked": 0, "verified": 0, "repaired": 0, "unavailable": 0,
        "orphans_retired": 0, "faculty_checked": 0, "faculty_updated": 0,
    }
    for enabled, allow_repair, kind, table, reference in (
        (config("official_ingestion"), True, "marks", "managed_copies", marks),
        (config("content_reads") or publication, publication, "material", "educational_materials", materials),
    ):
        if not enabled:
            continue
        join, condition = reference.split(" WHERE ", 1)
        rows = query(f"""
            SELECT m.id,m.provider_id,COALESCE(r.digest, to_jsonb(m)->>'digest') AS digest,
                   COALESCE(r.byte_size,(to_jsonb(m)->>'byte_size')::bigint) AS byte_size,
                   r.snapshot_ref,r.snapshot_deleted_at,f.provider_id AS faculty_provider_id,
                   f.availability,root.id AS root_id,root.active,root.provider_drive_id,y.start_year,
                   c.state AS copy_state,c.download_check_requested_at
            FROM faheem_mvp.{table} m {join}
            LEFT JOIN faheem_mvp.drive_files f ON f.id=r.file_id
            LEFT JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id
            LEFT JOIN faheem_mvp.academic_years y ON y.id=root.academic_year_id
            LEFT JOIN faheem_mvp.managed_copy_checks c ON c.kind=%s AND c.reference=m.id::text
            WHERE {condition} AND (c.checked_at IS NULL OR c.checked_at<statement_timestamp()-interval '15 minutes'
                OR c.provider_id<>m.provider_id OR c.download_check_requested_at IS NOT NULL)
            ORDER BY c.download_check_requested_at NULLS LAST,c.checked_at NULLS FIRST,m.id LIMIT 25
        """, (kind,))
        for item in rows:
            outcome = _reconcile_copy(drive, kind, item, allow_repair=allow_repair)
            if outcome in {"verified", "repaired", "unavailable"}:
                summary["checked"] += 1
                summary[outcome] += 1
    has_managed_lister = callable(getattr(type(drive), "list_managed_files", None)) or "list_managed_files" in getattr(drive, "__dict__", {})
    if has_managed_lister:
        summary["orphans_retired"] = _reconcile_managed_orphans(drive)
    if (config("official_ingestion") or publication) and (
        has_managed_lister or "reconcile_faculty" in getattr(drive, "__dict__", {})
    ):
        checked_f, updated_f = _reconcile_faculty_sources(drive)
        summary["faculty_checked"] = checked_f
        summary["faculty_updated"] = updated_f
    return summary
