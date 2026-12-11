import hmac
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from rest_framework import serializers as s

from .identity import EVIDENCE, audit, student_query
from .publication import emit, invalidate, invalidate_records
from .support import arabic_key, config, digest, digits, encoded, execute, insert, json_value, like_pattern, one, query, require


RESULTS_PAGE_SIZE = 50
EVALUATION_BATCH_SIZE = 50


_PUBLISHED_RESULTS_SQL = """
        SELECT s.id AS scope_id,s.course_id,s.academic_year_id,s.exam_session_id,c.name AS course,
               c.original_study_year_id AS study_year,y.label AS academic_year,y.start_year,
               e.label AS session,e.official_order,g.final_mark,g.missing_reason,g.components,
               g.publication_version,s.version,s.committed_at,v.committed_at AS result_published_at,
               CASE WHEN a.scope_id IS NULL THEN 'published' ELSE 'updating' END AS phase,c.code AS course_code
        FROM faheem_mvp.current_grades g JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
        JOIN faheem_mvp.publication_versions v ON v.scope_id=g.scope_id AND v.version=g.publication_version
        LEFT JOIN faheem_mvp.publication_activity a ON a.scope_id=s.id
        JOIN faheem_mvp.courses c ON c.id=s.course_id JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
        WHERE g.academic_record_id=(SELECT id FROM linked WHERE provenance='faculty')
          AND (%s::bigint IS NULL OR s.course_id=%s)
          AND (%s::bigint IS NULL OR s.academic_year_id=%s)
"""


def student_results_page(account, course=None, year=None, *, page=1, session_token=None):
    result = student_results(account, course, year, session_token=session_token)
    published = len(result["attempts"])
    total = published + len(result["pending"])
    start = (page - 1) * RESULTS_PAGE_SIZE
    stop = start + RESULTS_PAGE_SIZE
    result["attempts"] = result["attempts"][start:stop]
    result["pending"] = result["pending"][max(0, start - published):max(0, stop - published)]
    result["pagination"] = {"page": page, "page_size": RESULTS_PAGE_SIZE, "total": total, "published": published,
                            "previous": page - 1 if page > 1 else None, "next": page + 1 if stop < total else None}
    return result


def student_results(account, course=None, year=None, *, session_token=None):
    require(config("academic_reads"), 503)
    # A single statement keeps publication versions and evaluation state on the same database snapshot.
    rows = student_query(f"""
        WITH linked AS (
            SELECT r.id,r.official_name,r.provenance,p.input_revision,p.computed_revision,p.result,p.computed_at
            FROM faheem_mvp.academic_account_links l
            JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
            LEFT JOIN faheem_mvp.derived_academic_states p ON p.academic_record_id=r.id AND r.provenance='faculty'
            WHERE l.account_id=(SELECT account_id FROM request_account) AND l.ended_at IS NULL AND r.replaced_by IS NULL
        ), published AS ({_PUBLISHED_RESULTS_SQL}), pending AS (
            SELECT s.id AS scope_id,c.name AS course,y.label AS academic_year,e.label AS session,y.start_year
            FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.assessment_enrollments i ON i.scope_id=s.id
            JOIN faheem_mvp.courses c ON c.id=s.course_id JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
            JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
            WHERE s.state='pending' AND i.academic_record_id=(SELECT id FROM linked WHERE provenance='faculty')
              AND (%s::bigint IS NULL OR s.course_id=%s) AND (%s::bigint IS NULL OR s.academic_year_id=%s)
        ), periods AS (
            SELECT y.label,y.start_year,p.version AS policy_version,e.result,e.input_revision,e.computed_at
            FROM faheem_mvp.annual_academic_evaluations e JOIN faheem_mvp.academic_years y ON y.id=e.academic_year_id
            LEFT JOIN faheem_mvp.academic_policies p ON p.id=e.policy_id
            WHERE e.academic_record_id=(SELECT id FROM linked WHERE input_revision IS NOT NULL)
        ), period_courses AS (
            SELECT DISTINCT referenced.id::bigint AS id
            FROM periods p CROSS JOIN LATERAL (
                SELECT jsonb_array_elements_text(COALESCE(p.result->'never_attempted','[]')
                    || COALESCE(p.result->'outstanding_courses','[]') || COALESCE(p.result->'carried_courses','[]')) AS id
                UNION ALL SELECT jsonb_object_keys(COALESCE(p.result->'attempt_counts','{{}}'))
            ) referenced
        )
        SELECT linked.*,
            (SELECT json_agg(a ORDER BY a.start_year DESC,a.official_order DESC,a.course_code) FROM published a) AS attempts,
            (SELECT json_agg(p ORDER BY p.start_year DESC,p.scope_id) FROM pending p) AS pending,
            (SELECT json_agg(p ORDER BY p.start_year) FROM periods p) AS periods,
            (SELECT json_object_agg(c.id,c.name) FROM period_courses ids JOIN faheem_mvp.courses c USING (id)) AS course_names
        FROM linked
    """, (course, course, year, year, course, course, year, year), account=account, session_token=session_token)
    linked = rows[0] if rows else None
    record = {key: linked[key] for key in ("id", "official_name", "provenance")} if linked else None
    projection = linked if linked and linked["input_revision"] is not None else None
    results = (linked and linked["attempts"]) or []
    pending = (linked and linked["pending"]) or []
    periods = (linked and linked["periods"]) or []
    course_names = {int(key): name for key, name in ((linked and linked["course_names"]) or {}).items()}
    for row in pending:
        del row["start_year"]
    for row in results:
        del row["course_code"]
        for key in ("committed_at", "result_published_at"):
            if row[key] is not None:
                row[key] = datetime.fromisoformat(row[key])
    fresh = projection and projection["computed_revision"] == projection["input_revision"] and projection["result"] is not None
    numeric = [row["final_mark"] for row in results if row["final_mark"] is not None]
    for period in periods:
        if period["computed_at"] is not None:
            period["computed_at"] = datetime.fromisoformat(period["computed_at"])
        period["updating"] = period["input_revision"] != projection["input_revision"]
        value = period["result"]
        if period["updating"]:
            value.pop("effective_courses", None)
        for label, key in (("carried", "carried_courses"), ("outstanding", "outstanding_courses"), ("unattempted", "never_attempted")):
            period[label] = [course_names[course] for course in value.get(key, []) if course in course_names]
        period["course_attempts"] = [{"name": course_names[int(key)], "count": count,
                                      "assisted": key in value.get("assisted_attempts", {})}
                                     for key, count in value.get("attempt_counts", {}).items() if int(key) in course_names]
    if projection and projection["result"] and not fresh:
        projection["result"].pop("effective_courses", None)
    return {"record": record, "attempts": results, "pending": pending, "progress": progress_series(results),
            "academic_periods": periods,
            "summary": {"highest": max(numeric, default=None), "lowest": min(numeric, default=None)},
            "evaluation": {"state": "current" if fresh else "pending",
                           "computed_at": projection["computed_at"] if projection else None,
                           "result": projection["result"] if fresh else None,
                           "previous_result": projection["result"] if projection and not fresh else None}}


def mean(marks):
    if not marks:
        return None
    return str((Decimal(sum(marks)) / len(marks)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def progress_series(results):
    years = {}
    for row in results:
        if row["final_mark"] is not None:
            entry = years.setdefault(row["academic_year"], {})
            entry.setdefault(row["course_id"], row["final_mark"])
    return [{"year": year, "mean": mean(list(grades.values())), "highest": max(grades.values()),
             "lowest": min(grades.values()), "courses": len(grades)}
            for year, grades in sorted(years.items())]


def record_search(account, name="", year=None, exam=None, course=None, page=1, directory=False, *, session_token=None):
    require(config("academic_reads"), 503)
    normalized = arabic_key(name)
    require(1 <= page <= 1000 and len(name) <= 150, 422)
    if directory:
        require(config("record_directory_approval"), 403)
        require(len(normalized) >= 3 or exam is not None, 422)
    if exam is not None:
        exam = digits(exam.strip())
        require(year is not None and re.fullmatch(r"[0-9]{1,32}", exam), 422)
    if directory:
        scope = "r.provenance='faculty'"
    else:
        scope = """r.id=(SELECT academic_record_id FROM faheem_mvp.academic_account_links
                         WHERE account_id=(SELECT account_id FROM request_account) AND ended_at IS NULL)"""
    rows = student_query(f"""
        SELECT r.id,r.official_name,r.provenance,d.name AS department
        FROM faheem_mvp.academic_records r LEFT JOIN faheem_mvp.departments d ON d.code=r.department_code
        WHERE r.replaced_by IS NULL AND {scope}
        AND r.normalized_name LIKE %s AND (%s::bigint IS NULL OR EXISTS (
            SELECT 1 FROM faheem_mvp.yearly_exam_identities i WHERE i.academic_record_id=r.id
            AND i.academic_year_id=%s AND (%s::text IS NULL OR i.exam_number=%s)))
        AND (%s::bigint IS NULL OR EXISTS (
            SELECT 1 FROM faheem_mvp.current_grades g JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
            WHERE g.academic_record_id=r.id AND s.course_id=%s AND (%s::bigint IS NULL OR s.academic_year_id=%s)))
        ORDER BY (r.normalized_name=%s) DESC,r.normalized_name,r.id LIMIT 11 OFFSET %s
    """, (like_pattern(name) + "%", year, year, exam, exam, course, course, year, year, normalized, (page - 1) * 10),
        account=account, session_token=session_token)
    fields = ("official_name", "department", "provenance") if directory else ("id", "official_name", "provenance")
    return {"items": [{key: row[key] for key in fields} for row in rows[:10]],
            "page": page, "has_more": len(rows) > 10}


def own_record_search(account, name="", year=None, exam=None, course=None):
    return record_search(account, name, year, exam, course)["items"]


def search_courses(value):
    if len(arabic_key(value)) < 2:
        return []
    return query("""
        SELECT DISTINCT c.id,c.name,c.original_study_year_id FROM faheem_mvp.course_aliases a
        JOIN faheem_mvp.courses c ON c.id=a.course_id WHERE a.normalized_alias LIKE %s ORDER BY c.name,c.id LIMIT 25
    """, (like_pattern(value) + "%",))


def calculate(results, rules, curriculum, complete, *, period_rules=None, overrides=None, study_year=None,
              previous_assistance=None, department=None, academic_start_year=None):
    courses = {}
    selected_scopes = {}
    counts = Counter()
    missing_policy = False
    for attempt in results:
        course, mark = attempt["course_id"], attempt["final_mark"]
        applicable = rules if period_rules is None else period_rules.get(attempt["academic_year_id"])
        if not applicable:
            missing_policy = True
            continue
        if (attempt["official_order"] not in applicable["eligible_session_orders"]
                or (mark is None and not applicable["include_missing_attempts"])):
            continue
        counts[course] += 1
        if course in courses:
            continue
        outcome = "pending" if mark is None else ("passed" if mark >= applicable["pass_mark"] else "failed")
        scope = attempt.get("scope_id")
        if outcome == "failed" and scope is not None and (previous_assistance or {}).get(course) == scope:
            outcome = "passed_assistance"
        selected_scopes[course] = scope
        courses[course] = {"study_year": attempt["study_year"], "mark": mark, "outcome": outcome}
    never = [course for course in curriculum if not counts[course]]
    failed = {course: row for course, row in courses.items() if row["outcome"] == "failed"}
    pending = any(row["outcome"] == "pending" for row in courses.values())
    ready = bool(complete and curriculum and not never and not pending and not missing_policy)
    applied_authority = None
    if ready:
        for rule in rules["assistance"]:
            valid_year = "first_year" not in rule or (
                academic_start_year is not None and rule["first_year"] <= academic_start_year <= rule["last_year"])
            if (not valid_year or ("study_years" in rule and study_year not in rule["study_years"])
                    or ("departments" in rule and department not in rule["departments"])):
                continue
            matching = [course for course, row in failed.items() if row["mark"] == rule["candidate_mark"]]
            if len(failed) == rule["outstanding"] and len(matching) == rule["courses"]:
                for course in matching:
                    courses[course]["outcome"] = "passed_assistance"
                    failed.pop(course)
                applied_authority = rule.get("authority_ref")
                break
    accepted = [row for row in courses.values() if row["outcome"].startswith("passed")]
    carried = set(failed)
    for course, include in (overrides or {}).items():
        if include:
            carried.add(course)
        else:
            carried.discard(course)
    promotion = None
    if ready:
        promotion = "pass" if not carried else ("promoted" if len(carried) <= rules["promotion_limit"] else "fail")
    supplementary = rules.get("supplementary")
    graduation = rules.get("graduation")
    return {"state": "evaluated" if ready else "pending", "effective_courses": courses,
            "attempt_counts": dict(counts), "never_attempted": never, "outstanding_courses": list(failed),
            "assisted_attempts": {course: selected_scopes[course] for course, row in courses.items()
                                  if row["outcome"] == "passed_assistance" and selected_scopes[course] is not None},
            "carried_courses": sorted(carried), "missing_period_policy": missing_policy,
            "assistance_authority": applied_authority,
            "annual": {year: mean([row["mark"] for row in accepted if row["study_year"] == year]) for year in range(1, 6)},
            "cumulative": mean([row["mark"] for row in accepted]), "promotion": promotion,
            "supplementary_eligible": (supplementary["min_outstanding"] <= len(carried) <= supplementary["max_outstanding"]
                                       and study_year in supplementary["study_years"]) if ready and supplementary else None,
            "graduation_eligible": (study_year == graduation["final_study_year"] and not failed and not carried
                                    and all(course in courses and courses[course]["outcome"].startswith("passed")
                                            for course in curriculum)) if ready and graduation else None}


def refresh_evaluation(record):
    refresh_evaluations([record])


def _by_record(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.pop("academic_record_id")].append(row)
    return grouped


@transaction.atomic
def refresh_evaluations(records, *, limit=None):
    # Serialize curriculum imports with evaluation, including a first evaluation racing an import.
    execute("LOCK TABLE faheem_mvp.curriculum_courses IN SHARE MODE")
    projections = query("""
        SELECT academic_record_id,input_revision FROM faheem_mvp.derived_academic_states
        WHERE academic_record_id=ANY(%s::bigint[]) AND computed_revision IS DISTINCT FROM input_revision
        ORDER BY academic_record_id LIMIT %s FOR UPDATE
    """, (records, limit))
    if not projections:
        return []
    records = [row["academic_record_id"] for row in projections]
    attempts = _by_record(query("""
        SELECT g.academic_record_id,g.scope_id,g.publication_version,g.final_mark,s.course_id,s.academic_year_id,
               c.original_study_year_id AS study_year,y.start_year,e.official_order
        FROM faheem_mvp.current_grades g JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
        JOIN faheem_mvp.courses c ON c.id=s.course_id JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
        WHERE g.academic_record_id=ANY(%s::bigint[])
        ORDER BY g.academic_record_id,y.start_year DESC,e.official_order DESC,c.code
    """, (records,)))
    periods = _by_record(query("""
        WITH record_years AS (
            SELECT g.academic_record_id,s.academic_year_id FROM faheem_mvp.current_grades g
            JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id WHERE g.academic_record_id=ANY(%s::bigint[])
            UNION
            SELECT academic_record_id,academic_year_id FROM faheem_mvp.year_end_inputs
            WHERE academic_record_id=ANY(%s::bigint[])
        )
        SELECT r.academic_record_id,y.id,y.start_year,e.study_year_id,e.completeness_ref,p.id AS policy_id,p.version,p.rules
        FROM record_years r JOIN faheem_mvp.academic_years y ON y.id=r.academic_year_id
        LEFT JOIN faheem_mvp.year_end_inputs e ON e.academic_year_id=y.id AND e.academic_record_id=r.academic_record_id
        LEFT JOIN faheem_mvp.academic_policies p ON p.activated_at IS NOT NULL AND y.start_year BETWEEN p.first_year AND p.last_year
        ORDER BY r.academic_record_id,y.start_year
    """, (records, records)))
    curricula = _by_record(query("""
        SELECT r.id AS academic_record_id,r.department_code,c.id,c.original_study_year_id FROM faheem_mvp.academic_records r
        LEFT JOIN faheem_mvp.curriculum_courses p ON p.department_code=r.department_code
        LEFT JOIN faheem_mvp.courses c ON c.id=p.course_id
        WHERE r.id=ANY(%s::bigint[]) ORDER BY r.id,c.id
    """, (records,)))
    enrollments = _by_record(query("""
        SELECT a.academic_record_id,a.scope_id,s.academic_year_id FROM faheem_mvp.assessment_enrollments a
        JOIN faheem_mvp.publication_scopes s ON s.id=a.scope_id WHERE a.academic_record_id=ANY(%s::bigint[])
        ORDER BY a.academic_record_id,a.scope_id
    """, (records,)))
    overrides = _by_record(query("""
        SELECT DISTINCT ON (academic_record_id,academic_year_id,course_id)
            academic_record_id,academic_year_id,course_id,is_carried,policy_id
        FROM faheem_mvp.carried_course_overrides WHERE academic_record_id=ANY(%s::bigint[])
        ORDER BY academic_record_id,academic_year_id,course_id,id DESC
    """, (records,)))
    evaluated = []
    for projection in projections:
        record = projection["academic_record_id"]
        evaluated.append(_evaluate_record(projection, attempts[record], periods[record], curricula[record],
                                          enrollments[record], overrides[record]))
    execute("""
        WITH projections AS (
            SELECT * FROM jsonb_to_recordset(%s) AS p(academic_record_id bigint,input_revision bigint,
                fingerprint text,result jsonb,periods jsonb)
        ), evaluated AS (
            SELECT p.academic_record_id,p.input_revision,e.* FROM projections p
            CROSS JOIN LATERAL jsonb_to_recordset(p.periods) AS e(academic_year_id bigint,policy_id uuid,result jsonb)
        ), saved AS (
            INSERT INTO faheem_mvp.annual_academic_evaluations
                (academic_record_id,academic_year_id,policy_id,input_revision,result)
            SELECT academic_record_id,academic_year_id,policy_id,input_revision,result
            FROM evaluated ORDER BY academic_record_id,academic_year_id
            ON CONFLICT (academic_record_id,academic_year_id) DO UPDATE SET
                policy_id=excluded.policy_id,input_revision=excluded.input_revision,result=excluded.result,computed_at=now()
        ), removed AS (
            DELETE FROM faheem_mvp.annual_academic_evaluations old USING projections p
            WHERE old.academic_record_id=p.academic_record_id AND old.input_revision<>p.input_revision
              AND NOT EXISTS (SELECT 1 FROM evaluated e WHERE e.academic_record_id=old.academic_record_id
                AND e.academic_year_id=old.academic_year_id)
        )
        UPDATE faheem_mvp.derived_academic_states d SET computed_revision=p.input_revision,
            input_fingerprint=p.fingerprint,result=p.result,computed_at=now()
        FROM projections p WHERE d.academic_record_id=p.academic_record_id
    """, (json_value(evaluated),))
    return records


def _evaluate_record(projection, results, periods, profile, enrollment, overrides):
    department = profile[0]["department_code"]
    curriculum = [{"id": row["id"], "original_study_year_id": row["original_study_year_id"]}
                  for row in profile if row["id"] is not None]
    known_scopes = {row["scope_id"] for row in results if row["final_mark"] is not None}
    period_rules = {period["id"]: period["rules"] for period in periods}
    revision = projection["input_revision"]
    result = {"state": "policy_unavailable"}
    assistance = {}
    evaluated_periods = []
    for period in periods:
        period_id, study_year = period["id"], period["study_year_id"]
        result = {"state": "policy_unavailable"}
        if period["policy_id"]:
            expected = {row["scope_id"] for row in enrollment if row["academic_year_id"] == period_id}
            complete = period["completeness_ref"] and expected and expected <= known_scopes
            selected = [row for row in results if row["start_year"] <= period["start_year"]]
            effective_curriculum = [row["id"] for row in curriculum if row["original_study_year_id"] <= (study_year or 5)]
            active = {row["course_id"]: row["is_carried"] for row in overrides
                      if row["academic_year_id"] == period_id and row["policy_id"] == period["policy_id"]}
            result = calculate(selected, period["rules"], effective_curriculum, complete, period_rules=period_rules,
                               overrides=active, study_year=study_year, previous_assistance=assistance,
                               department=department, academic_start_year=period["start_year"])
            assistance = result["assisted_attempts"]
            result["policy_version"] = period["version"]
        evaluated_periods.append({"academic_year_id": period_id, "policy_id": period["policy_id"], "result": result})
    fingerprint = digest(encoded([revision, periods, curriculum, enrollment, overrides, results]))
    return {"academic_record_id": projection["academic_record_id"], "input_revision": revision,
            "fingerprint": fingerprint, "result": result, "periods": evaluated_periods}


@transaction.atomic
def set_carried_override(actor, record, year, course, carried, reason, evidence):
    from .admin_access import allows

    require(allows(actor, "policy") and config("policy_activation"), 403)
    require(EVIDENCE.fullmatch(evidence) and re.fullmatch(r"[A-Z_]{3,60}", reason), 422)
    projection = one("""
        SELECT input_revision,computed_revision FROM faheem_mvp.derived_academic_states
        WHERE academic_record_id=%s FOR UPDATE
    """, (record,))
    require(projection and projection["input_revision"] == projection["computed_revision"], 409)
    active = one("""
        SELECT e.result,e.policy_id FROM faheem_mvp.annual_academic_evaluations e
        JOIN faheem_mvp.academic_years y ON y.id=e.academic_year_id
        JOIN faheem_mvp.year_end_inputs i ON i.academic_year_id=y.id AND i.academic_record_id=e.academic_record_id
        JOIN faheem_mvp.academic_records r ON r.id=e.academic_record_id
        JOIN faheem_mvp.curriculum_courses c ON c.department_code=r.department_code AND c.course_id=%s
        JOIN faheem_mvp.courses course ON course.id=c.course_id AND course.original_study_year_id<=i.study_year_id
        WHERE e.academic_year_id=%s AND e.academic_record_id=%s AND y.start_year=%s AND r.provenance='faculty'
          AND r.replaced_by IS NULL AND e.result->>'state'='evaluated'
    """, (course, year, record, config("open_academic_year")))
    require(active and active["policy_id"], 409, "OVERRIDE_PERIOD_NOT_ELIGIBLE")
    previous = course in active["result"].get("carried_courses", active["result"]["outstanding_courses"])
    if previous == carried:
        return
    entry = insert("carried_course_overrides", {"academic_record_id": record, "academic_year_id": year,
        "course_id": course, "policy_id": active["policy_id"], "was_carried": previous, "is_carried": carried,
        "signer": actor, "evidence_ref": evidence, "reason": reason}, returning="id")
    invalidate(record)
    emit("CarriedCourseOverrideChanged", f"carried-override:{entry}", {"record_ids": [record]})
    audit("carried_course_override_changed", actor, entry, evidence)


def ranking_enabled():
    return bool(config("academic_reads") and config("ranking_approval") and config("ranking_ties") == "competition")


def ranking_choices(scope):
    require(ranking_enabled(), 503)
    if scope == "course":
        return {"publications": query("""
            SELECT s.id,c.name AS course,y.label AS academic_year,e.label AS session
            FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.courses c ON c.id=s.course_id
            JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
            JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
            WHERE s.state='published' ORDER BY y.start_year DESC,c.name,e.official_order,s.id
        """)}
    if scope in {"study_year", "department"}:
        choices = {"academic_years": query("SELECT start_year,label FROM faheem_mvp.academic_years ORDER BY start_year DESC"),
                   "study_years": range(4, 6) if scope == "department" else range(1, 6)}
        if scope == "department":
            choices["departments"] = query("SELECT code,name FROM faheem_mvp.departments ORDER BY name,code")
        return choices
    return {}


def _course_ranking(scope_id):
    return _ranked_rows("""
        SELECT s.id,s.state AS publication_state,s.version AS publication_version,s.committed_at AS published_at,
               c.name AS course,y.start_year AS academic_start_year,y.label AS academic_year,e.label AS session,
               (a.scope_id IS NOT NULL) AS publication_updating
        FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.courses c ON c.id=s.course_id
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
        LEFT JOIN faheem_mvp.publication_activity a ON a.scope_id=s.id WHERE s.id=%s
    """, """
        SELECT r.id,g.final_mark::numeric AS score,b.published_at AS computed_at,FALSE AS stale,NULL::text AS evaluated_policy
        FROM board b JOIN faheem_mvp.current_grades g ON g.scope_id=b.id
        JOIN faheem_mvp.academic_records r ON r.id=g.academic_record_id
        WHERE b.publication_state='published' AND r.provenance='faculty' AND r.replaced_by IS NULL
    """, (scope_id,))


def _cohort_ranking(study_year, academic_start_year, department):
    return _ranked_rows("""
        SELECT target.study_year,target.department_code,dep.name AS department,COALESCE(y.start_year,target.academic_start_year)
               AS academic_start_year,y.label AS academic_year,p.id AS active_policy,p.version AS policy_version
        FROM (VALUES (%s::smallint,%s::smallint,%s::text)) target(study_year,academic_start_year,department_code)
        LEFT JOIN faheem_mvp.departments dep ON dep.code=target.department_code
        LEFT JOIN faheem_mvp.academic_years y ON y.start_year=COALESCE(target.academic_start_year,(
            SELECT max(y.start_year) FROM faheem_mvp.year_end_inputs h
            JOIN faheem_mvp.academic_years y ON y.id=h.academic_year_id
            JOIN faheem_mvp.yearly_exam_identities i ON i.academic_year_id=h.academic_year_id
              AND i.academic_record_id=h.academic_record_id
            JOIN faheem_mvp.academic_records r ON r.id=h.academic_record_id
            WHERE h.study_year_id=target.study_year AND r.provenance='faculty' AND r.replaced_by IS NULL
              AND (target.department_code IS NULL OR r.department_code=target.department_code)
        ))
        LEFT JOIN faheem_mvp.academic_policies p ON p.activated_at IS NOT NULL AND y.start_year BETWEEN p.first_year AND p.last_year
    """, """
        SELECT r.id,CASE WHEN e.policy_id=b.active_policy AND e.result->>'state'='evaluated'
                   THEN ((e.result->'annual')->>b.study_year::text)::numeric END AS score,
               e.computed_at, (b.active_policy IS NOT NULL AND (d.academic_record_id IS NULL
                   OR d.computed_revision IS DISTINCT FROM d.input_revision
                   OR e.input_revision IS DISTINCT FROM d.input_revision
                   OR e.policy_id IS DISTINCT FROM b.active_policy)) AS stale,
               b.policy_version AS evaluated_policy
        FROM board b JOIN faheem_mvp.academic_years y ON y.start_year=b.academic_start_year
        JOIN faheem_mvp.year_end_inputs h ON h.academic_year_id=y.id AND h.study_year_id=b.study_year
        JOIN faheem_mvp.yearly_exam_identities i ON i.academic_year_id=h.academic_year_id
          AND i.academic_record_id=h.academic_record_id
        JOIN faheem_mvp.academic_records r ON r.id=h.academic_record_id
        LEFT JOIN faheem_mvp.derived_academic_states d ON d.academic_record_id=r.id
        LEFT JOIN faheem_mvp.annual_academic_evaluations e ON e.academic_record_id=r.id AND e.academic_year_id=y.id
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
          AND (b.department_code IS NULL OR r.department_code=b.department_code)
    """, (study_year, academic_start_year, department))


def _overall_ranking():
    return _ranked_rows("SELECT TRUE AS overall", """
        SELECT r.id,CASE WHEN d.result->>'state'='evaluated' AND p.id IS NOT NULL
                   THEN (d.result->>'cumulative')::numeric END AS score,
               d.computed_at,(d.computed_revision IS DISTINCT FROM d.input_revision) AS stale,p.version AS evaluated_policy
        FROM faheem_mvp.derived_academic_states d JOIN faheem_mvp.academic_records r ON r.id=d.academic_record_id
        LEFT JOIN faheem_mvp.academic_policies p ON p.version=d.result->>'policy_version' AND p.activated_at IS NOT NULL
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
    """, ())


def _ranked_rows(board_sql, candidates_sql, parameters):
    return query(f"""
        WITH board AS ({board_sql}), candidates AS ({candidates_sql}), ranked AS (
            SELECT id,score,computed_at,rank() OVER (ORDER BY score DESC) AS position
            FROM candidates WHERE score IS NOT NULL AND NOT stale ORDER BY score DESC,id LIMIT 50
        ), freshness AS (
            SELECT COALESCE(bool_or(stale),FALSE) AS evaluations_updating,
                   max(computed_at) FILTER (WHERE score IS NOT NULL AND NOT stale) AS evaluated_at,
                   array_agg(DISTINCT evaluated_policy ORDER BY evaluated_policy)
                       FILTER (WHERE score IS NOT NULL AND NOT stale AND evaluated_policy IS NOT NULL) AS evaluated_policies
            FROM candidates
        )
        SELECT board.*,freshness.*,ranked.id AS ranked_record,ranked.score,ranked.computed_at,ranked.position
        FROM board CROSS JOIN freshness LEFT JOIN ranked ON TRUE ORDER BY ranked.position,ranked.id
    """, parameters)


def ranking_board(scope, key):
    require(ranking_enabled(), 503)
    key = digits(key)
    if scope == "course":
        require(re.fullmatch(r"[0-9]{1,19}", key) and 0 < int(key) < 2**63, 422)
        key = str(int(key))
        rows = _course_ranking(int(key))
    elif scope in {"study_year", "department"}:
        department = None
        cohort = key
        if scope == "department":
            department, _, cohort = key.partition("/")
            require(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", department), 422)
        year, separator, start_year = cohort.partition("/")
        require(year in ({"4", "5"} if department else {"1", "2", "3", "4", "5"}), 422)
        require(not separator or (re.fullmatch(r"[0-9]{4}", start_year) and 1900 <= int(start_year) <= 2200), 422)
        rows = _cohort_ranking(int(year), int(start_year) if separator else None, department)
        if rows[0]["academic_start_year"] is not None:
            key = f"{year}/{rows[0]['academic_start_year']}"
            if department:
                key = f"{department}/{key}"
    else:
        require(scope == "overall" and not key, 422)
        rows = _overall_ranking()

    context = rows[0] if rows else {}
    items = [{"participant": hmac.digest(settings.SECRET_KEY.encode(), f"{scope}|{key}|{row['ranked_record']}".encode(),
                                        "sha256").hex()[:12], "position": row["position"],
              "score": f"{row['score']:.2f}", "computed_at": row["computed_at"]} for row in rows if row["ranked_record"] is not None]
    if context.get("evaluations_updating") or context.get("publication_updating"):
        state = "updating"
    elif context.get("publication_state") == "pending":
        state = "pending"
    else:
        state = "ready" if items else "empty"
    fields = ("study_year", "department", "academic_start_year", "academic_year", "course", "session", "publication_version")
    return {"scope": scope, "key": key, "state": state, "ties": "competition", "items": items,
            "context": {field: context[field] for field in fields if context.get(field) is not None},
            "policy_versions": [context["policy_version"]] if context.get("policy_version") else context.get("evaluated_policies") or [],
            "as_of": context.get("published_at") or context.get("evaluated_at")}


def rankings(scope, key):
    return ranking_board(scope, key)["items"]


class Assistance(s.Serializer):
    outstanding = s.IntegerField(min_value=1, max_value=20)
    candidate_mark = s.IntegerField(min_value=0, max_value=99)
    courses = s.IntegerField(min_value=1, max_value=20)
    authority_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z", required=False)
    first_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    last_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    study_years = s.ListField(child=s.IntegerField(min_value=1, max_value=5), min_length=1, max_length=5, required=False)
    departments = s.ListField(child=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z"), min_length=1, max_length=30, required=False)


class Supplementary(s.Serializer):
    min_outstanding = s.IntegerField(min_value=1, max_value=20)
    max_outstanding = s.IntegerField(min_value=1, max_value=20)
    study_years = s.ListField(child=s.IntegerField(min_value=1, max_value=5), min_length=1, max_length=5)


class Graduation(s.Serializer):
    final_study_year = s.IntegerField(min_value=1, max_value=5)


class PolicyRules(s.Serializer):
    pass_mark = s.IntegerField(min_value=1, max_value=100)
    eligible_session_orders = s.ListField(child=s.IntegerField(min_value=1, max_value=100), min_length=1, max_length=10)
    include_missing_attempts = s.BooleanField()
    promotion_limit = s.IntegerField(min_value=0, max_value=20)
    assistance = Assistance(many=True, max_length=20)
    supplementary = Supplementary(required=False)
    graduation = Graduation(required=False)


class Policy(s.Serializer):
    version = s.CharField(max_length=60)
    first_year = s.IntegerField(min_value=1900, max_value=2200)
    last_year = s.IntegerField(min_value=1900, max_value=2200)
    authority_ref = s.CharField(max_length=150)
    rules = PolicyRules()


def validated(serializer, payload):
    parsed = serializer(data=payload)
    require(parsed.is_valid(), 422, "INVALID_INPUT")
    return parsed.validated_data


@transaction.atomic
def stage_policy(payload, *, actor=None):
    if actor is not None:
        from .admin_access import allows

        require(allows(actor, "policy"), 403)
    data = validated(Policy, payload)
    rules = data["rules"]
    require(set(payload["rules"]) == set(rules) and data["first_year"] <= data["last_year"], 422)
    orders = rules["eligible_session_orders"]
    assistance = rules["assistance"]
    require(len(set(orders)) == len(orders) and len({rule["candidate_mark"] for rule in assistance}) == len(assistance)
            and all(rule["courses"] <= rule["outstanding"] and rule["candidate_mark"] < rules["pass_mark"]
                    for rule in assistance), 422)
    for raw, rule in zip(payload["rules"]["assistance"], assistance):
        require(set(raw) == set(rule) and ("first_year" in rule) == ("last_year" in rule), 422)
        if {"study_years", "departments", "first_year"} & rule.keys():
            require(rule.get("authority_ref"), 422, "ASSISTANCE_AUTHORITY_REQUIRED")
        if "first_year" in rule:
            require(data["first_year"] <= rule["first_year"] <= rule["last_year"] <= data["last_year"], 422)
    if supplementary := rules.get("supplementary"):
        require(set(payload["rules"]["supplementary"]) == set(supplementary)
                and supplementary["min_outstanding"] <= supplementary["max_outstanding"]
                and len(set(supplementary["study_years"])) == len(supplementary["study_years"]), 422)
    if graduation := rules.get("graduation"):
        require(set(payload["rules"]["graduation"]) == set(graduation), 422)
    require(EVIDENCE.fullmatch(data["authority_ref"]), 422)
    policy = insert("academic_policies", {"id": uuid4(), **data, "rules": json_value(rules)}, returning="id", ignore=True)
    if policy:
        audit("policy_draft_staged", actor, policy, data["authority_ref"])
        return policy
    existing = one("SELECT * FROM faheem_mvp.academic_policies WHERE version=%s", (data["version"],))
    require(existing and all(existing[key] == value for key, value in data.items()), 409, "POLICY_DRAFT_CONFLICT")
    return existing["id"]


def policy_preview(policy_id):
    policy = one("""
        SELECT id,version,first_year,last_year,authority_ref,rules,activated_at FROM faheem_mvp.academic_policies WHERE id=%s
    """, (policy_id,))
    require(policy, 404)
    prior = one("""
        SELECT version,rules FROM faheem_mvp.academic_policies WHERE activated_at IS NOT NULL AND id<>%s
        AND first_year<=%s ORDER BY first_year DESC LIMIT 1
    """, (policy_id, policy["first_year"]))
    population = one("""
        SELECT count(DISTINCT i.academic_record_id) AS official_records,count(DISTINCT i.academic_year_id) AS roster_years
        FROM faheem_mvp.yearly_exam_identities i JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        WHERE y.start_year BETWEEN %s AND %s
    """, (policy["first_year"], policy["last_year"]))
    prior_rules = prior["rules"] if prior else {}
    return {**policy, **population, "comparison_version": prior["version"] if prior else None,
            "changed_rules": sorted(key for key in policy["rules"].keys() | prior_rules.keys()
                                    if policy["rules"].get(key) != prior_rules.get(key))}


@transaction.atomic
def activate_policy(policy_id, actor, authority):
    require(config("policy_activation"), 503)
    execute("LOCK TABLE faheem_mvp.academic_policies IN SHARE ROW EXCLUSIVE MODE")
    policy = one("SELECT * FROM faheem_mvp.academic_policies WHERE id=%s FOR UPDATE", (policy_id,))
    require(policy and hmac.compare_digest(policy["authority_ref"].encode(), authority.encode()), 422)
    if policy["activated_at"]:
        return
    start = config("open_academic_year")
    require(start and start <= policy["first_year"] <= start + 1, 422, "POLICY_OUT_OF_WINDOW")
    require(not one("""
        SELECT 1 FROM faheem_mvp.academic_policies WHERE activated_at IS NOT NULL
        AND first_year<=%s AND last_year>=%s
    """, (policy["last_year"], policy["first_year"])), 409, "POLICY_PERIOD_CONFLICT")
    execute("UPDATE faheem_mvp.academic_policies SET activated_at=now(),activation_actor=%s WHERE id=%s", (actor, policy_id))
    audit("policy_activated", actor, policy_id, authority)
    records = [row["academic_record_id"] for row in query("""
        SELECT DISTINCT i.academic_record_id FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id WHERE y.start_year BETWEEN %s AND %s ORDER BY i.academic_record_id
    """, (policy["first_year"], policy["last_year"]))]
    invalidate_records(records)
    for index in range(0, len(records), 100):
        emit("AcademicPolicyActivated", f"policy:{policy_id}:{index // 100}", {"record_ids": records[index:index + 100]})
