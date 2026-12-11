from collections import Counter

from django.db import transaction
from rest_framework import serializers as s

from .academic import validated
from .support import execute, one, query, require


class ExpectedGrade(s.Serializer):
    exam_number = s.RegexField(r"\A[0-9]{1,32}\Z")
    final_mark = s.IntegerField(min_value=0, max_value=100, allow_null=True)
    missing_reason = s.ChoiceField(choices=("blank", "unreadable", "absent", "conflict"), allow_null=True)
    source_digest = s.RegexField(r"\A[a-f0-9]{64}\Z")

    def validate(self, data):
        if (data["final_mark"] is None) == (data["missing_reason"] is None):
            raise s.ValidationError("Provide either an expected mark or its missing reason.")
        return data


class PilotExpectation(s.Serializer):
    scope_id = s.IntegerField(min_value=1, max_value=2**63 - 1)
    publication_version = s.IntegerField(min_value=1, max_value=2**63 - 1)
    accepted_source_digest = s.RegexField(r"\A[a-f0-9]{64}\Z")
    evidence_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z")
    grades = ExpectedGrade(many=True, min_length=1, max_length=20_000)
    job = s.UUIDField(required=False)
    job_state = s.ChoiceField(choices=("published", "no_change", "pending", "blocked", "superseded"), required=False)
    dispositions = s.DictField(child=s.IntegerField(min_value=0, max_value=20_000), required=False)

    def validate(self, data):
        if ("job" in data) != ("job_state" in data) or ("dispositions" in data and "job" not in data):
            raise s.ValidationError("Supply the job ID with its expected terminal state.")
        return data


@transaction.atomic
def verify_publication(payload):
    """Compare one published scope without returning names, marks or exam numbers."""
    data = validated(PilotExpectation, payload)
    execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    scope = one("""
        SELECT s.id,s.state,s.version,r.digest FROM faheem_mvp.publication_scopes s
        LEFT JOIN faheem_mvp.source_metadata_observations a ON a.id=s.accepted_observation_id
        LEFT JOIN faheem_mvp.source_revisions r ON r.id=a.revision_id WHERE s.id=%s
    """, (data["scope_id"],))
    require(scope, 404, "PILOT_SCOPE_UNKNOWN")
    rows = query("""
        SELECT i.exam_number,g.final_mark,g.missing_reason,r.digest AS source_digest
        FROM faheem_mvp.current_grades g JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
        JOIN faheem_mvp.academic_records student ON student.id=g.academic_record_id
        LEFT JOIN faheem_mvp.yearly_exam_identities i ON i.academic_year_id=s.academic_year_id
          AND i.academic_record_id=student.id AND student.provenance='faculty' AND student.replaced_by IS NULL
        JOIN faheem_mvp.source_revisions r ON r.id=g.source_revision_id WHERE g.scope_id=%s
    """, (scope["id"],))
    expected = {row["exam_number"]: row for row in data["grades"]}
    require(len(expected) == len(data["grades"]), 422, "PILOT_DUPLICATE_EXAM_NUMBER")
    actual = {row["exam_number"]: row for row in rows if row["exam_number"] is not None}
    checks = {
        "publication_version_matches": scope["state"] == "published" and scope["version"] == data["publication_version"],
        "accepted_source_matches": scope["digest"] == data["accepted_source_digest"],
        "missing_rows": len(expected.keys() - actual.keys()),
        "unexpected_rows": len(actual.keys() - expected.keys()) + len(rows) - len(actual),
        "mismatched_rows": sum(actual[key] != expected[key] for key in expected.keys() & actual.keys()),
    }
    if "job" in data:
        job = one("""
            SELECT j.state,j.attempt,v.version FROM faheem_mvp.processing_jobs j
            LEFT JOIN faheem_mvp.publication_versions v ON v.job_id=j.id AND v.scope_id=j.scope_id
            WHERE j.id=%s AND j.scope_id=%s
        """, (data["job"], scope["id"]))
        checks["job_state_matches"] = bool(job and job["state"] == data["job_state"])
        if data["job_state"] == "published":
            checks["job_publication_matches"] = bool(job and job["version"] == data["publication_version"])
        if "dispositions" in data:
            evidence = query("""
                SELECT disposition FROM faheem_mvp.processing_row_evidence WHERE job_id=%s AND attempt=%s
            """, (data["job"], job["attempt"] if job else 0))
            checks["row_dispositions_match"] = Counter(row["disposition"] for row in evidence) == Counter(data["dispositions"])
    passed = all(value if isinstance(value, bool) else value == 0 for value in checks.values())
    return {"matched": passed, "scope_id": scope["id"], "evidence_ref": data["evidence_ref"], "checks": checks}
