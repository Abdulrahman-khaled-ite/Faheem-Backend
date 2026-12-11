"""Populate a disposable Faheem database with synthetic data for deploy/load.js."""

import argparse
import os
import sys
from pathlib import Path
from uuid import uuid4


YEARS = (2024, 2025)
COURSE_COUNT = 6


def seed_references(size):
    from apps.mvp import reference
    from apps.mvp.support import digest, encoded

    courses = []
    for n in range(1, COURSE_COUNT + 1):
        period = (n - 1) // 3
        courses.append({"code": f"LOAD-{n}", "name": f"Synthetic course {n}", "study_year": period + 1, "semester": 1,
                        "aliases": [], "departments": ["FIXTURE"], "offerings": [{"year": YEARS[period], "sessions": [1]}]})
    catalogue = {
        "authority_ref": "synthetic-capacity-curriculum",
        "departments": [{"code": "FIXTURE", "name": "Synthetic department"}],
        "calendar": [{"start_year": year, "sessions": [{"order": 1, "name": "First session"}]} for year in YEARS],
        "courses": courses,
    }
    reference.import_catalogue(catalogue, digest(encoded(catalogue)))
    students = [
        {"university_id": f"LOAD-{n}", "exam_number": str(n), "official_name": f"Synthetic student {n}",
         "department_code": "FIXTURE"}
        for n in range(1, size + 1)
    ]
    for year in YEARS:
        roster = {"start_year": year, "source_ref": f"synthetic-capacity-roster-{year}", "students": students}
        reference.import_roster(roster, digest(encoded(roster)))
    return students


def seed_accounts(records):
    from apps.mvp.identity import _new_session
    from apps.mvp.support import insert

    tokens = []
    for i, record in enumerate(records, start=1):
        account = insert("student_accounts", {"phone": f"09{i:08}", "display_name": f"Synthetic student {i}",
                         "phone_evidence_ref": "synthetic-fixture", "password_hash": "!synthetic-unused"}, returning="id")
        insert("academic_account_links", {"account_id": account, "academic_record_id": record["id"],
                                           "evidence_ref": "synthetic-fixture"})
        tokens.append(_new_session(account))
    return tokens


def publish_scope(item, students):
    from django.utils.timezone import now

    from apps.mvp.drive import register_root
    from apps.mvp.ingestion import prepare_marks
    from apps.mvp.parser_scope import register_profile
    from apps.mvp.publication import publish_marks
    from apps.mvp.support import digest, encoded, execute, insert

    scope = item["id"]
    root = f"load-root-{scope}"
    name = f"file-{root}"
    profile = f"profile-{scope}"
    headers = {"course": item["name"], "calendar_year": item["label"], "session": item["session"], "final_column": "Final"}
    register_profile({"profile_id": profile, "scope_id": scope, "evidence_ref": "synthetic-fixture",
                      "schema": {"context": {key: {"text": value} for key, value in headers.items()}}})
    register_root({"root_id": root, "scope_id": scope, "start_year": item["start_year"],
                   "parser_profile_id": profile, "evidence_ref": "synthetic-fixture"})
    execute("UPDATE faheem_mvp.faculty_roots SET active=true WHERE id=%s", (root,))
    file_id = insert("drive_files", {"root_id": root, "provider_id": name, "scope_id": scope, "parent_id": root,
                     "name": "synthetic.pdf", "availability": "available"}, returning="id")
    revision = insert("source_revisions", {"file_id": file_id, "digest": digest(name), "byte_size": 100,
                      "snapshot_ref": str(uuid4())}, returning="id")
    insert("source_metadata_observations", {"file_id": file_id, "revision_id": revision, "provider_version": 1,
           "modified_at": now(), "created_at": now(), "discovery_order": revision})
    insert("managed_copies", {"revision_id": revision, "provider_id": f"copy-{root}", "verified_at": now()})
    job = prepare_marks(scope)
    rows = [
        {"row_ref": f"page:{i // 100 + 1}/row:{i % 100 + 1}", "exam_number": entry["exam_number"],
         "raw_name": entry["official_name"], "state": "valid", "mark": 55 + (i + scope) % 46, "components": {}}
        for i, entry in enumerate(students)
    ]
    manifest = {"schema_version": "1.0", "job_id": job, "attempt": 1, "revision_id": revision, "profile_id": profile,
                "context_verified": True, "page_context": [headers] * ((len(rows) + 99) // 100), "rows": rows}
    if publish_marks(job, 1, manifest, digest(encoded(manifest))) != "published":
        raise RuntimeError(f"Could not publish the synthetic marks for scope {scope}.")
    print(f"Published {len(rows)} synthetic marks for scope {scope}.", flush=True)


def seed_evaluations(students, records, scopes):
    from apps.mvp import academic, reference
    from apps.mvp.support import digest, encoded, execute, insert, json_value

    insert("telegram_admins", {"telegram_id": 1010, "role": "admin", "scopes": json_value(["policy"])})
    draft = {"version": "synthetic-load", "first_year": YEARS[0], "last_year": YEARS[-1], "authority_ref": "synthetic-policy",
             "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                       "promotion_limit": 4, "assistance": []}}
    academic.activate_policy(academic.stage_policy(draft), 1010, "synthetic-policy")
    exam_numbers = [entry["exam_number"] for entry in students]
    rosters = {"source_ref": "synthetic-enrollment", "assessments": [
        {"scope_id": item["id"], "snapshot_version": 1, "exam_numbers": exam_numbers} for item in scopes
    ]}
    reference.import_enrollments(rosters, digest(encoded(rosters)))
    execute("""
        INSERT INTO faheem_mvp.year_end_inputs (academic_record_id,academic_year_id,study_year_id,completeness_ref)
        SELECT r.id,y.id,y.start_year-%s,'synthetic-completion'
        FROM faheem_mvp.academic_records r CROSS JOIN faheem_mvp.academic_years y
    """, (YEARS[0] - 1,))
    record_ids = [record["id"] for record in records]
    for start in range(0, len(record_ids), academic.EVALUATION_BATCH_SIZE):
        academic.refresh_evaluations(record_ids[start:start + academic.EVALUATION_BATCH_SIZE])


def setup_django():
    project = Path(__file__).parent.joinpath("../../FaheemBE/project").resolve()
    sys.path.insert(0, str(project if (project / "manage.py").is_file() else Path.cwd()))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")
    import django

    django.setup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Name of the empty test database configured in Django.")
    parser.add_argument("--students", type=int, default=1000)
    parser.add_argument("--tokens", type=Path, required=True, help="New file for the synthetic bearer tokens.")
    args = parser.parse_args()
    if not 1 <= args.students <= 5000:
        parser.error("Choose a synthetic student count between 1 and 5000.")

    setup_django()

    from django.db import connection, transaction

    from apps.mvp.support import config, encoded, execute, one, query

    if connection.vendor != "postgresql" or one("SELECT current_database() AS name")["name"] != args.database:
        parser.error("Django must be connected to the named disposable PostgreSQL database.")
    if config("official_ingestion") or config("content_publication"):
        parser.error("Disable live marks and content ingestion for the synthetic fixture.")
    if not config("policy_activation") or config("open_academic_year") != YEARS[0]:
        parser.error(f"Enable policy activation and set FAHEEM_OPEN_ACADEMIC_YEAR={YEARS[0]} for the fixture.")
    token_file = open(args.tokens, "x", encoding="ascii", opener=lambda path, flags: os.open(path, flags, 0o600))
    try:
        with token_file, transaction.atomic():
            execute("LOCK TABLE faheem_mvp.courses IN SHARE ROW EXCLUSIVE MODE")
            if one("""
                SELECT 1 WHERE EXISTS (SELECT 1 FROM faheem_mvp.student_accounts)
                  OR EXISTS (SELECT 1 FROM faheem_mvp.academic_records) OR EXISTS (SELECT 1 FROM faheem_mvp.courses)
            """):
                parser.error("Choose a fresh database containing no accounts, academic records or courses.")
            students = seed_references(args.students)
            records = query("SELECT id FROM faheem_mvp.academic_records ORDER BY id")
            tokens = seed_accounts(records)
            scopes = query("""
                SELECT s.id,c.name,y.label,y.start_year,e.label AS session
                FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.courses c ON c.id=s.course_id
                JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
                JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id ORDER BY s.id
            """)
            for item in scopes:
                publish_scope(item, students)
            seed_evaluations(students, records, scopes)
            marks = one("SELECT count(*) AS count FROM faheem_mvp.current_grades")["count"]
            if marks != len(scopes) * len(students) or len(tokens) != args.students:
                raise RuntimeError("The synthetic catalogue was only partially published.")
            token_file.write(encoded(tokens))
            token_file.flush()
    except BaseException:
        args.tokens.unlink(missing_ok=True)
        raise
    print(f"{len(tokens)} synthetic sessions and {marks} published marks ready.")


if __name__ == "__main__":
    main()
