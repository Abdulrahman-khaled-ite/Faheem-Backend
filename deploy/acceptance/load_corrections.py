"""Run synthetic PDF corrections beside student load on an isolated Compose stack."""

import argparse
from html import escape
from time import monotonic
from uuid import uuid4

from seed_load import COURSE_COUNT, setup_django


ROWS_PER_PAGE = 40
ROW_HEIGHT = 16
BODY_TOP = 100
HEADERS = (
    ("course", "course", 20, 12, 290),
    ("calendar_year", "label", 20, 32, 180),
    ("session", "session", 20, 52, 180),
    ("final_column", "final_column", 300, 72, 370),
)


def correction_pdf(scope, rows):
    from weasyprint import HTML

    source = {**scope, "final_column": "Official final"}
    context, heading = {}, []
    for key, field, left, top, right in HEADERS:
        label = source[field]
        context[key] = {"text": label, "rect": [left - 1, top - 1, right, top + 13]}
        heading.append(f'<span style="left:{left}pt;top:{top}pt">{escape(label)}</span>')
    pages = []
    for first in range(0, rows, ROWS_PER_PAGE):
        cells = list(heading)
        for i in range(first, min(first + ROWS_PER_PAGE, rows)):
            top = BODY_TOP + ROW_HEIGHT * (i - first) + 2
            cells.append(f'<span style="left:22pt;top:{top}pt">{i + 1}</span>')
            cells.append(f'<span style="left:110pt;top:{top}pt">Synthetic student {i + 1}</span>')
            if i % 10:
                mark = 25 + (i + scope["scope_id"]) % 25
                cells.append(f'<span style="left:310pt;top:{top}pt">{mark}</span>')
        pages.append("<section>" + "".join(cells) + "</section>")
    styles = """
        @page { size: 520pt 752pt; margin: 0; }
        body { margin: 0; font: 8pt monospace; }
        section { position: relative; height: 750pt; break-after: page; }
        span { position: absolute; white-space: nowrap; }
    """
    pdf = HTML(string=f"<style>{styles}</style>{''.join(pages)}").write_pdf()
    profile = {"context": context, "body": [20, BODY_TOP, 450, BODY_TOP + ROW_HEIGHT * ROWS_PER_PAGE],
               "row_height": ROW_HEIGHT, "columns": {"exam_number": [20, 96], "name": [105, 290], "final": [300, 370]}}
    return pdf, profile


def sources():
    from apps.mvp.support import query

    return query("""
        SELECT s.id AS scope_id,s.version,c.name AS course,y.label,e.label AS session,
               f.id AS file_id,f.provider_id,f.root_id,o.created_at
        FROM faheem_mvp.publication_scopes s
        JOIN faheem_mvp.courses c ON c.id=s.course_id
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
        JOIN faheem_mvp.drive_files f ON f.scope_id=s.id
        JOIN faheem_mvp.faculty_roots r ON r.id=f.root_id AND r.active
        JOIN faheem_mvp.source_metadata_observations o ON o.file_id=f.id AND o.provider_version=1
        WHERE c.code LIKE 'LOAD-%%' AND f.provider_id='file-load-root-'||s.id
          AND r.evidence_ref='synthetic-fixture' AND r.provider_drive_id IS NULL
        ORDER BY s.id
    """)


def prepare(scopes, rows):
    from django.db import transaction
    from django.utils.timezone import now

    from apps.mvp.ingestion import prepare_marks
    from apps.mvp.parser_scope import register_profile
    from apps.mvp.support import digest, execute, insert, one, private_path, store_private

    if any(scope["version"] != 1 for scope in scopes) or one("""
        SELECT 1 FROM faheem_mvp.source_metadata_observations WHERE provider_version>=2 LIMIT 1
    """):
        raise RuntimeError("Seed a fresh synthetic load database before preparing corrections.")

    paths = []
    try:
        with transaction.atomic():
            for scope in scopes:
                scope_id = scope["scope_id"]
                pdf, schema = correction_pdf(scope, rows)
                profile = f"load-correction-{scope_id}"
                register_profile({"profile_id": profile, "scope_id": scope_id, "evidence_ref": "synthetic-load-correction",
                                  "schema": schema})
                execute("UPDATE faheem_mvp.faculty_roots SET parser_profile_id=%s WHERE id=%s", (profile, scope["root_id"]))
                snapshot = str(uuid4())
                path = private_path("snapshots", snapshot + ".pdf")
                store_private(path, pdf)
                paths.append(path)
                revision = insert("source_revisions", {"file_id": scope["file_id"], "digest": digest(pdf), "byte_size": len(pdf),
                                  "snapshot_ref": snapshot}, returning="id")
                insert("source_metadata_observations", {"file_id": scope["file_id"], "revision_id": revision,
                       "provider_version": 2, "modified_at": now(), "created_at": scope["created_at"], "discovery_order": revision})
                if prepare_marks(scope_id) is None:
                    raise RuntimeError(f"Could not prepare the synthetic correction for scope {scope_id}.")
    except BaseException:
        for path in paths:
            path.unlink(missing_ok=True)
        raise
    print(f"Queued {len(scopes)} corrections with {rows} synthetic PDF rows each.", flush=True)


class SyntheticDrive:
    def __init__(self, jobs, scopes):
        self.metadata_by_file = {row["provider_id"]: {"id": row["provider_id"], "name": "correction.pdf",
            "parents": [row["root_id"]], "mimeType": "application/pdf", "trashed": False, "version": "2"} for row in scopes}
        self.digests = {row["digest"] for row in jobs}

    def metadata(self, provider_id):
        return self.metadata_by_file.get(provider_id)

    def stage_copy(self, reference, pdf, *, year=None):
        from apps.mvp.support import digest, private_path, store_private

        if digest(pdf) not in self.digests:
            raise RuntimeError("Unexpected synthetic managed-copy contents.")
        provider = f"synthetic-copy-{reference}"
        store_private(private_path("synthetic-managed", provider + ".pdf"), pdf)
        return provider

    def verified_copy(self, provider_id, checksum, byte_size, *, year=None):
        from apps.mvp.support import digest, private_path

        try:
            pdf = private_path("synthetic-managed", provider_id + ".pdf").read_bytes()
        except FileNotFoundError:
            return False
        return len(pdf) == byte_size and digest(pdf) == checksum


def process(scopes, rows, students):
    from django.conf import settings
    from django.test.utils import override_settings

    from apps.mvp import ingestion, operations
    from apps.mvp.support import one, query

    jobs = query("""
        SELECT j.id,j.scope_id,r.digest
        FROM faheem_mvp.processing_jobs j JOIN faheem_mvp.source_revisions r ON r.id=j.revision_id
        WHERE j.state='queued' AND j.expected_version=1 AND j.parser_profile_id LIKE 'load-correction-%%'
    """)
    if len(jobs) != len(scopes) or {row["scope_id"] for row in jobs} != {row["scope_id"] for row in scopes}:
        raise RuntimeError("Prepare one synthetic correction per scope before starting the worker.")
    queue = operations.queue_connection()
    key = operations.queue_key("marks")
    if queue.llen(key):
        raise RuntimeError("Use an isolated, empty marks queue.")
    drive = SyntheticDrive(jobs, scopes)
    pending = {row["id"]: row["scope_id"] for row in jobs}
    with override_settings(MVP_CONFIG={**settings.MVP_CONFIG, "official_ingestion": True}):
        operations.dispatch_marks(queue)
        for _ in jobs:
            entry = queue.brpop(key, timeout=3)
            if not entry or entry[1] not in pending:
                raise RuntimeError("The expected synthetic correction was unavailable on Redis.")
            job = entry[1]
            scope_id = pending.pop(job)
            started = monotonic()
            ingestion.process_marks(job, drive)
            result = one("SELECT state,reason,summary FROM faheem_mvp.processing_jobs WHERE id=%s", (job,))
            expected_blanks = (rows + 9) // 10
            if (result["state"] != "published" or result["summary"].get("rows") != rows
                    or result["summary"].get("dispositions", {}).get("fallback_blank") != expected_blanks):
                raise RuntimeError(f"Correction for scope {scope_id} failed verification: {result}")
            print(f"Published scope {scope_id} in {monotonic() - started:.2f}s with {expected_blanks} blank fallbacks.",
                  flush=True)
    check_grades(scopes, rows, students)


def check_grades(scopes, rows, students):
    from apps.mvp.support import one

    for scope in scopes:
        scope_id = scope["scope_id"]
        actual = one("""
            WITH grades AS (
                SELECT g.final_mark,g.publication_version,s.version,i.exam_number::int-1 AS n
                FROM faheem_mvp.current_grades g JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
                JOIN faheem_mvp.yearly_exam_identities i ON i.academic_record_id=g.academic_record_id
                 AND i.academic_year_id=s.academic_year_id
                WHERE g.scope_id=%s
            )
            SELECT count(*) AS total, count(*) FILTER (WHERE publication_version=2) AS corrected,
                bool_and((version=2 AND CASE WHEN n<%s AND n%%10<>0
                    THEN publication_version=2 AND final_mark=25+(n+%s)%%25
                    ELSE publication_version=1 AND final_mark=55+(n+%s)%%46 END) IS TRUE) AS correct
            FROM grades
        """, (scope_id, rows, scope_id, scope_id))
        if actual["total"] != students or not actual["correct"] or actual["corrected"] != rows - (rows + 9) // 10:
            raise RuntimeError(f"Unexpected committed grades for synthetic scope {scope_id}.")


def drain_effects():
    from apps.mvp import operations
    from apps.mvp.support import one

    began = monotonic()
    batches = 0
    while operations._deliver_event():
        batches += 1
    status = one("""
        SELECT (SELECT count(*) FROM faheem_mvp.outbox_events WHERE delivered_at IS NULL) AS pending,
               (SELECT count(*) FROM faheem_mvp.derived_academic_states
                WHERE computed_revision IS DISTINCT FROM input_revision) AS stale
    """)
    if status["pending"] or status["stale"]:
        raise RuntimeError(f"Synthetic effects were incomplete: {status['pending']} pending events, "
                           f"{status['stale']} stale evaluations.")
    print(f"Verified a clean outbox and current evaluations in {monotonic() - began:.2f}s across {batches} batches.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "process", "effects"))
    parser.add_argument("--database", required=True)
    parser.add_argument("--rows", type=int)
    args = parser.parse_args()
    setup_django()
    from django.db import connection

    from apps.mvp.support import config, one, recovery_held

    if (not args.database.startswith("faheem_synthetic_") or connection.vendor != "postgresql"
            or one("SELECT current_database() AS name")["name"] != args.database
            or recovery_held() or config("official_ingestion") or config("content_publication")):
        parser.error("Use an isolated synthetic database with live ingestion and publication disabled.")
    fixture = one("""
        SELECT count(*) AS students,bool_and(phone_evidence_ref='synthetic-fixture') AS synthetic
        FROM faheem_mvp.student_accounts
    """)
    scopes = sources()
    if (not fixture["synthetic"] or len(scopes) != COURSE_COUNT
            or one("SELECT count(*) AS total FROM faheem_mvp.publication_scopes")["total"] != COURSE_COUNT):
        parser.error("Load the synthetic student fixture.")
    if args.action == "effects":
        drain_effects()
        return
    if args.rows is None or not 2 <= args.rows <= min(5000, fixture["students"]):
        parser.error("Choose at least two correction rows without exceeding the synthetic student count.")
    if args.action == "prepare":
        prepare(scopes, args.rows)
    else:
        if not config("ingestion_token"):
            parser.error("Configure the isolated extraction service's signing secret.")
        process(scopes, args.rows, fixture["students"])


if __name__ == "__main__":
    main()
