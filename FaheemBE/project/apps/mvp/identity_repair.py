import hmac
import re

from django.db import transaction

from .admin_access import allows
from .identity import EVIDENCE, audit
from .publication import emit, invalidate, scope_fingerprint
from .support import arabic_key, config, execute, insert, one, query, require


_INSUFFICIENT_EVIDENCE_MARKERS = {"name-only", "name_only", "reused-annual", "reused_annual"}


def require_approved_identity_evidence(evidence_ref):
    require(isinstance(evidence_ref, str) and EVIDENCE.fullmatch(evidence_ref), 422, "IDENTITY_EVIDENCE_INVALID")
    lowered = evidence_ref.strip().lower()
    require(lowered not in _INSUFFICIENT_EVIDENCE_MARKERS, 422, "IDENTITY_EVIDENCE_INSUFFICIENT")
    sources = config("identity_evidence_sources") or ()
    if sources:
        require(any(evidence_ref.startswith(prefix) for prefix in sources), 422, "IDENTITY_EVIDENCE_SOURCE_UNAPPROVED")


def _reconcile_overlap(actor, source, target, year, scope_ids, keep_exam, evidence):
    identities = {row["academic_record_id"]: row["exam_number"] for row in query("""
        SELECT academic_record_id,exam_number FROM faheem_mvp.yearly_exam_identities
        WHERE academic_year_id=%s AND academic_record_id=ANY(%s::bigint[]) ORDER BY academic_record_id FOR UPDATE
    """, (year, [source, target]))}
    require(len(identities) == 2 and keep_exam in identities.values(), 422, "CANONICAL_EXAM_NUMBER_UNVERIFIED")
    require(not one("""
        SELECT 1 FROM faheem_mvp.current_grades source
        JOIN faheem_mvp.current_grades target ON target.scope_id=source.scope_id AND target.academic_record_id=%s
        WHERE source.academic_record_id=%s AND source.scope_id=ANY(%s::bigint[])
        AND (source.final_mark,source.missing_reason,source.components)
              IS DISTINCT FROM (target.final_mark,target.missing_reason,target.components)
    """, (target, source, scope_ids)), 409, "OFFICIAL_MARK_CONFLICT_REQUIRES_SOURCE_REVIEW")
    require(not one("""
        SELECT 1 FROM faheem_mvp.year_end_inputs source
        JOIN faheem_mvp.year_end_inputs target USING (academic_year_id)
        WHERE source.academic_record_id=%s AND target.academic_record_id=%s AND source.academic_year_id=%s
          AND source.study_year_id<>target.study_year_id
    """, (source, target, year)), 409, "STUDY_YEAR_CONFLICT_REQUIRES_REVIEW")
    require(not one("""
        WITH latest AS (
            SELECT DISTINCT ON (academic_record_id,course_id) academic_record_id,course_id,policy_id,is_carried
            FROM faheem_mvp.carried_course_overrides WHERE academic_year_id=%s
              AND academic_record_id=ANY(%s::bigint[]) ORDER BY academic_record_id,course_id,id DESC
        )
        SELECT 1 FROM latest source JOIN latest target USING (course_id)
        WHERE source.academic_record_id=%s AND target.academic_record_id=%s
          AND (source.policy_id,source.is_carried) IS DISTINCT FROM (target.policy_id,target.is_carried)
    """, (year, [source, target], source, target)), 409, "ACADEMIC_OVERRIDE_CONFLICT_REQUIRES_REVIEW")

    retire, retain = (source, target) if identities[target] == keep_exam else (target, source)
    insert("retired_yearly_exam_identities", {"academic_year_id": year, "exam_number": identities[retire],
        "canonical_record_id": target, "retired_by": actor, "evidence_ref": evidence})
    execute("DELETE FROM faheem_mvp.yearly_exam_identities WHERE academic_year_id=%s AND academic_record_id=%s",
            (year, retire))
    for table in ("current_grades", "assessment_enrollments"):
        execute(f"""
            DELETE FROM faheem_mvp.{table} retired USING faheem_mvp.{table} retained
            WHERE retired.scope_id=retained.scope_id AND retired.scope_id=ANY(%s::bigint[])
              AND retired.academic_record_id=%s AND retained.academic_record_id=%s
        """, (scope_ids, retire, retain))
    execute("""
        DELETE FROM faheem_mvp.year_end_inputs retired USING faheem_mvp.year_end_inputs retained
        WHERE retired.academic_year_id=retained.academic_year_id AND retired.academic_year_id=%s
          AND retired.academic_record_id=%s AND retained.academic_record_id=%s
    """, (year, retire, retain))
    execute("""
        UPDATE faheem_mvp.carried_course_overrides SET academic_record_id=%s
        WHERE academic_record_id=%s AND academic_year_id=%s
    """, (target, source, year))
    if retire == source:
        execute("""
            UPDATE faheem_mvp.yearly_exam_identities SET evidence_ref=%s,verified_at=now()
            WHERE academic_year_id=%s AND academic_record_id=%s
        """, (evidence, year, target))
    return int(retire == source)


@transaction.atomic
def move_official_identity(actor, source, target, evidence, *, year=None, keep_exam=None):
    require(config("academic_claims") and allows(actor, "identity") and allows(actor, "publication"), 403)
    require(source != target, 422)
    require_approved_identity_evidence(evidence)
    years = [row["academic_year_id"] for row in query("""
        SELECT i.academic_year_id FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        WHERE i.academic_record_id=%s AND (%s::bigint IS NULL OR i.academic_year_id=%s)
        ORDER BY y.id FOR UPDATE OF y
    """, (source, year, year))]
    require(years or year is None, 404)
    require(keep_exam is None or year is not None, 422)
    scopes = [row["id"] for row in query("""
        SELECT id FROM faheem_mvp.publication_scopes WHERE academic_year_id=ANY(%s::bigint[]) ORDER BY id FOR UPDATE
    """, (years,))]
    records = query("""
        SELECT id FROM faheem_mvp.academic_records WHERE id=ANY(%s::bigint[]) AND provenance='faculty'
          AND replaced_by IS NULL ORDER BY id FOR UPDATE
    """, ([source, target],))
    require(len(records) == 2, 409)
    overlap = one("""
        SELECT 1 FROM faheem_mvp.yearly_exam_identities WHERE academic_record_id=%s AND academic_year_id=ANY(%s::bigint[])
    """, (target, years))
    require(not overlap or keep_exam is not None, 409, "ANNUAL_IDENTITY_COLLISION")
    affected_scopes = query("""
        SELECT scope_id FROM faheem_mvp.current_grades WHERE academic_record_id=%s AND scope_id=ANY(%s::bigint[])
    """, (source, scopes))
    retired_source = 0
    if keep_exam is not None:
        retired_source = _reconcile_overlap(actor, source, target, year, scopes, keep_exam, evidence)
    else:
        require(not one("""
            SELECT 1 FROM faheem_mvp.carried_course_overrides WHERE academic_record_id=ANY(%s::bigint[])
              AND academic_year_id=ANY(%s::bigint[])
        """, ([source, target], years)), 409, "ACADEMIC_OVERRIDE_REQUIRES_REVIEW")
    moved = execute("""
        UPDATE faheem_mvp.yearly_exam_identities SET academic_record_id=%s,evidence_ref=%s,verified_at=now()
        WHERE academic_record_id=%s AND academic_year_id=ANY(%s::bigint[])
    """, (target, evidence, source, years))
    require(moved + retired_source == len(years), 409)
    execute("""
        UPDATE faheem_mvp.current_grades SET academic_record_id=%s WHERE academic_record_id=%s
        AND scope_id=ANY(%s::bigint[])
    """, (target, source, scopes))
    for scope in affected_scopes:
        execute("UPDATE faheem_mvp.publication_scopes SET fingerprint=%s WHERE id=%s",
                (scope_fingerprint(scope["scope_id"]), scope["scope_id"]))
    execute("""
        UPDATE faheem_mvp.assessment_enrollments SET academic_record_id=%s
        WHERE academic_record_id=%s AND scope_id=ANY(%s::bigint[])
    """, (target, source, scopes))
    execute("""
        UPDATE faheem_mvp.year_end_inputs SET academic_record_id=%s
        WHERE academic_record_id=%s AND academic_year_id=ANY(%s::bigint[])
    """, (target, source, years))
    execute("DELETE FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=ANY(%s::bigint[])",
            ([source, target],))
    action = "official_identity_overlap_reconciled" if keep_exam is not None else "official_identity_year_reassigned"
    if year is None:
        remaining = one("SELECT 1 FROM faheem_mvp.yearly_exam_identities WHERE academic_record_id=%s", (source,))
        require(not remaining and not one("""
            SELECT 1 FROM faheem_mvp.current_grades WHERE academic_record_id=%s
        """, (source,)), 409)
        execute("UPDATE faheem_mvp.academic_records SET replaced_by=%s WHERE id=%s", (target, source))
        execute("""
            UPDATE faheem_mvp.academic_account_links SET academic_record_id=%s,evidence_ref=%s
            WHERE academic_record_id=%s AND ended_at IS NULL
        """, (target, evidence, source))
        execute("UPDATE faheem_mvp.record_claims SET state='rejected' WHERE record_id=%s AND state='pending'", (source,))
        execute("UPDATE faheem_mvp.claim_candidates SET consumed_at=now() WHERE record_id=%s AND consumed_at IS NULL",
                (source,))
        action = "official_identity_merged"
    for record in sorted([source, target]):
        invalidate(record)
        execute("""
            UPDATE faheem_mvp.derived_academic_states SET result=NULL,computed_revision=NULL,computed_at=NULL,input_fingerprint=NULL
            WHERE academic_record_id=%s
        """, (record,))
    audit(action, actor, f"{source}/{target}" + (f"/{year}" if year else ""), evidence)
    revision = one("SELECT input_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s", (source,))
    emit("OfficialIdentityReconciled", f"identity-repair:{source}:{revision['input_revision']}", {"record_ids": [source, target]})


@transaction.atomic
def stage_identity_intent(actor, job_id, row_ref, exam_number, university_id, official_name, evidence_ref,
                          evidence_origin, *, department_code=None):
    """Stage an evidence-backed identity resolution intent checked for independent corroboration."""
    require(config("academic_claims") and allows(actor, "identity") and allows(actor, "operations"), 403)
    require(isinstance(row_ref, str) and re.fullmatch(r"page:[1-9][0-9]{0,2}/row:[1-9][0-9]{0,2}", row_ref)
            and isinstance(exam_number, str) and re.fullmatch(r"[0-9]{1,32}", exam_number)
            and isinstance(university_id, str) and 1 <= len(university_id.strip()) <= 64
            and isinstance(official_name, str) and 1 <= len(official_name.strip()) <= 250
            and isinstance(evidence_origin, str) and re.fullmatch(r"[0-9a-f]{64}", evidence_origin), 422)
    require_approved_identity_evidence(evidence_ref)
    university_id = university_id.strip()
    normalized = arabic_key(official_name)
    require(bool(normalized), 422)
    if department_code is not None:
        require(one("SELECT 1 FROM faheem_mvp.departments WHERE code=%s", (department_code,)), 422, "DEPARTMENT_UNKNOWN")

    job = one("""
        SELECT j.id,j.scope_id,j.observation_id,r.digest AS source_digest,s.academic_year_id
        FROM faheem_mvp.processing_jobs j
        JOIN faheem_mvp.source_revisions r ON r.id=j.revision_id
        JOIN faheem_mvp.publication_scopes s ON s.id=j.scope_id
        WHERE j.id=%s FOR UPDATE OF j
    """, (job_id,))
    require(job, 404)
    require(not hmac.compare_digest(evidence_origin, job["source_digest"]), 409, "CORROBORATION_ORIGIN_NOT_INDEPENDENT")

    row = one("""
        SELECT attempt,evidence_key,disposition,reviewed_at FROM faheem_mvp.processing_row_evidence
        WHERE job_id=%s AND row_ref=%s ORDER BY attempt DESC LIMIT 1 FOR UPDATE
    """, (job_id, row_ref))
    require(row and row["disposition"] in {"unknown_exam_number", "identity_mismatch"} and row["reviewed_at"] is None, 409)

    require(not one("""
        SELECT 1 FROM faheem_mvp.retired_yearly_exam_identities WHERE academic_year_id=%s AND exam_number=%s
    """, (job["academic_year_id"], exam_number)), 409, "RETIRED_ANNUAL_NUMBER_REQUIRES_REVIEW")

    existing_year = one("""
        SELECT academic_record_id,evidence_origin FROM faheem_mvp.yearly_exam_identities
        WHERE academic_year_id=%s AND exam_number=%s
    """, (job["academic_year_id"], exam_number))
    existing_record = one("""
        SELECT id,normalized_name,provenance,replaced_by FROM faheem_mvp.academic_records
        WHERE university_id=%s FOR UPDATE
    """, (university_id,))
    if existing_record:
        require(existing_record["provenance"] == "faculty" and existing_record["replaced_by"] is None
                and existing_record["normalized_name"] == normalized, 409, "OFFICIAL_RECORD_CONFLICT")
    if existing_year:
        require(not existing_year["evidence_origin"]
                or not hmac.compare_digest(existing_year["evidence_origin"], evidence_origin),
                409, "CORROBORATION_ORIGIN_NOT_INDEPENDENT")
        require(existing_record and existing_year["academic_record_id"] == existing_record["id"],
                409, "ANNUAL_NUMBER_CONFLICT")

    conflicting_origin = one("""
        SELECT 1 FROM faheem_mvp.official_identity_intents
        WHERE evidence_origin=%s AND (
            (observation_id=%s AND row_ref=%s AND (university_id<>%s OR lower(official_name)<>lower(%s)))
            OR (exam_number=%s AND university_id<>%s)
        )
    """, (evidence_origin, job["observation_id"], row_ref, university_id, official_name.strip(),
          exam_number, university_id))
    require(not conflicting_origin, 409, "CORROBORATION_ORIGIN_NOT_INDEPENDENT")

    execute("""
        INSERT INTO faheem_mvp.official_identity_intents
            (observation_id,row_ref,exam_number,university_id,official_name,department_code,
             evidence_ref,evidence_origin,approved_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (observation_id,row_ref) DO NOTHING
    """, (job["observation_id"], row_ref, exam_number, university_id, official_name.strip(),
          department_code, evidence_ref, evidence_origin, actor))
    require(execute("""
        UPDATE faheem_mvp.processing_row_evidence
        SET reviewed_at=now(),reviewed_by=%s,review_ref=%s,resolution='identity_intent_staged'
        WHERE job_id=%s AND attempt=%s AND evidence_key=%s AND reviewed_at IS NULL
    """, (actor, evidence_ref, job_id, row["attempt"], row["evidence_key"])), 409)
    audit("official_identity_intent_staged", actor, f"{job_id}/{row_ref}", evidence_ref)
    return {"observation_id": job["observation_id"], "row_ref": row_ref}


def inspect_annual_identity(actor, record_id):
    """Return a phone-free U10 dossier of annual identities, same-name collisions, and retired numbers."""
    require(allows(actor, "identity") and allows(actor, "publication"), 403)
    record = one("""
        SELECT id,university_id,official_name,normalized_name,department_code,provenance,replaced_by
        FROM faheem_mvp.academic_records WHERE id=%s
    """, (record_id,))
    require(record, 404)
    identities = query("""
        SELECT i.academic_year_id,y.start_year,y.label AS academic_year,i.exam_number,
               i.evidence_ref,i.evidence_origin,i.verified_at
        FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        WHERE i.academic_record_id=%s ORDER BY y.start_year DESC,i.exam_number
    """, (record_id,))
    same_name = query("""
        SELECT r.id,r.university_id,r.official_name,r.department_code
        FROM faheem_mvp.academic_records r
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
          AND r.normalized_name=%s AND r.id<>%s
        ORDER BY r.id LIMIT 15
    """, (record["normalized_name"], record_id))
    retired = query("""
        SELECT r.academic_year_id,y.start_year,r.exam_number,r.retired_by,r.evidence_ref,r.retired_at
        FROM faheem_mvp.retired_yearly_exam_identities r
        JOIN faheem_mvp.academic_years y ON y.id=r.academic_year_id
        WHERE r.canonical_record_id=%s ORDER BY y.start_year DESC,r.exam_number LIMIT 25
    """, (record_id,))
    linked = one("""
        SELECT count(*) AS total FROM faheem_mvp.academic_account_links
        WHERE academic_record_id=%s AND ended_at IS NULL
    """, (record_id,))["total"]
    audit("official_identity_inspected", actor, record_id)
    return {
        "record": {key: record[key] for key in ("id", "university_id", "official_name", "department_code", "provenance", "replaced_by")},
        "annual_identities": identities,
        "same_name_records": same_name,
        "retired_exams_pointing_here": retired,
        "active_linked_accounts": linked,
    }


def retired_exam_queue(actor, start_year, after="", limit=16):
    """Return retired annual exam numbers for an academic year for U10 review."""
    require(allows(actor, "identity") and allows(actor, "publication"), 403)
    return query("""
        SELECT r.exam_number,r.canonical_record_id,r.retired_by,r.evidence_ref,r.retired_at
        FROM faheem_mvp.retired_yearly_exam_identities r
        JOIN faheem_mvp.academic_years y ON y.id=r.academic_year_id
        WHERE y.start_year=%s AND r.exam_number>%s
        ORDER BY r.exam_number LIMIT %s
    """, (start_year, after, limit))
