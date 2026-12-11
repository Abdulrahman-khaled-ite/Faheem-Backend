from django.db import transaction

from .admin_access import allows
from .identity import EVIDENCE, audit
from .publication import emit, invalidate, scope_fingerprint
from .support import config, execute, insert, one, query, require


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
    require(source != target and EVIDENCE.fullmatch(evidence), 422)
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
