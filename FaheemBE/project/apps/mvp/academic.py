import hmac
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now
from rest_framework import serializers as s

from .identity import EVIDENCE, audit, student_query
from .publication import emit, invalidate, invalidate_records
from .support import arabic_key, config, digest, digits, encoded, execute, insert, is_policy_approved, json_value, like_pattern, one, query, require


RESULTS_PAGE_SIZE = 50
RECORD_SEARCH_PAGE_SIZE = 25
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
            SELECT r.id,r.official_name,r.provenance,d.name AS department,
                   p.input_revision,p.computed_revision,p.result,p.computed_at
            FROM faheem_mvp.academic_account_links l
            JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
            LEFT JOIN faheem_mvp.departments d ON d.code=r.department_code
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
    record = {key: linked[key] for key in ("id", "official_name", "provenance", "department")} if linked else None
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
            for key_name in ("effective_courses", "effective_course_details", "actual_pass_periods", "attempts_history"):
                value.pop(key_name, None)
        for label, key in (("carried", "carried_courses"), ("outstanding", "outstanding_courses"), ("unattempted", "never_attempted")):
            period[label] = [course_names[course] for course in value.get(key, []) if course in course_names]
        period["course_attempts"] = [{"name": course_names[int(key)], "count": count,
                                      "assisted": key in value.get("assisted_attempts", {})}
                                     for key, count in value.get("attempt_counts", {}).items() if int(key) in course_names]
    if projection and projection["result"] and not fresh:
        for key_name in ("effective_courses", "effective_course_details", "actual_pass_periods", "attempts_history"):
            projection["result"].pop(key_name, None)
    return {"record": record, "attempts": results, "pending": pending,
            "progress": progress_series(results, periods),
            "study_year_extrema": study_year_extrema(results),
            "academic_periods": periods,
            "summary": {"highest": max(numeric, default=None), "lowest": min(numeric, default=None)},
            "evaluation": {"state": "current" if fresh else "pending",
                           "computed_at": projection["computed_at"] if projection else None,
                           "result": projection["result"] if fresh else None,
                           "previous_result": projection["result"] if projection and not fresh else None}}


def _decimal_mean(marks):
    if not marks:
        return None
    return Decimal(sum(marks)) / Decimal(len(marks))


def format_percentage(value, *, include_symbol=True):
    """Format a 0-100 numeric ratio to two decimal places after full-precision division."""
    if value is None:
        return None
    amount = value if isinstance(value, Decimal) else Decimal(str(value))
    require(Decimal("0") <= amount <= Decimal("100"), 422, "PERCENTAGE_OUT_OF_RANGE")
    rounded = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{rounded}%" if include_symbol else str(rounded)


def mean(marks):
    return format_percentage(_decimal_mean(marks), include_symbol=False)


def study_year_extrema(results):
    by_year = defaultdict(dict)
    for row in results:
        if row["final_mark"] is not None:
            by_year[row["study_year"]].setdefault(row["course_id"], (row["course"], row["final_mark"]))
    extrema = []
    for study_year in sorted(by_year):
        items = list(by_year[study_year].values())
        high = max(mark for _, mark in items)
        low = min(mark for _, mark in items)
        extrema.append({
            "study_year": study_year,
            "highest": {"mark": high, "courses": sorted({name for name, mark in items if mark == high})},
            "lowest": {"mark": low, "courses": sorted({name for name, mark in items if mark == low})},
        })
    return extrema


def progress_series(results, periods=None):
    years = {}
    start_years = {}
    for row in results:
        if row["final_mark"] is not None:
            year_label = row["academic_year"]
            entry = years.setdefault(year_label, {})
            entry.setdefault(row["course_id"], row["final_mark"])
            if year_label not in start_years and row.get("start_year") is not None:
                start_years[year_label] = row["start_year"]
    period_by_label = {p["label"]: p for p in (periods or ())}
    for label, period in period_by_label.items():
        if label not in start_years and period.get("start_year") is not None:
            start_years[label] = period["start_year"]
    ordered_years = sorted(years.items(), key=lambda item: (start_years.get(item[0], 0), item[0]))
    series = []
    prev_mean = None
    for year, grades in ordered_years:
        marks = list(grades.values())
        avg_dec = _decimal_mean(marks)
        quantized_mean = avg_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        delta_str = None
        if prev_mean is not None:
            diff = (quantized_mean - prev_mean).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            delta_str = f"{diff:+}" if diff != Decimal("0.00") else "0.00"
        prev_mean = quantized_mean
        period = period_by_label.get(year)
        period_res = period["result"] if (period and not period.get("updating") and period["result"]) else {}
        carried_list = period_res.get("carried_courses") if period_res.get("state") == "evaluated" else None
        effective = period_res.get("effective_courses") or {}
        passed_count = (sum(1 for row in effective.values() if row.get("outcome", "").startswith("passed"))
                        if effective and period_res.get("state") == "evaluated" else None)
        series.append({
            "year": year,
            "start_year": start_years.get(year),
            "mean": str(quantized_mean),
            "percentage": f"{quantized_mean}%",
            "delta": delta_str,
            "highest": max(marks),
            "lowest": min(marks),
            "courses": len(grades),
            "passed_courses": passed_count,
            "carried_courses": len(carried_list) if carried_list is not None else None,
        })
    return series


def progress_chart_geometry(progress):
    """Build pure-coordinate SVG bar/trend geometry for RTL Web and WeasyPrint PDF reports."""
    if not progress:
        return None
    left, right, top, bottom = 48.0, 616.0, 24.0, 176.0
    plot_w, plot_h = right - left, bottom - top
    count = len(progress)
    slot = plot_w / count
    bar_w = round(min(54.0, slot * 0.42), 2)
    points = []
    polyline_coords = []
    for idx, point in enumerate(progress):
        val = max(0.0, min(100.0, float(point["mean"])))
        cx = round(left + slot * (idx + 0.5), 2)
        bar_h = round(max(2.0, (val / 100.0) * plot_h), 2)
        cy = round(bottom - (val / 100.0) * plot_h, 2)
        bar_y = round(bottom - bar_h, 2)
        bar_x = round(cx - bar_w / 2.0, 2)
        points.append({
            "year": str(point["year"]),
            "pct_label": point.get("percentage") or format_percentage(point["mean"]) or "",
            "cx": cx,
            "cy": cy,
            "value_y": round(max(14.0, cy - 8.0), 2),
            "bar_x": bar_x,
            "bar_y": bar_y,
            "bar_w": bar_w,
            "bar_h": bar_h,
        })
        polyline_coords.append(f"{cx},{cy}")
    return {
        "points": points,
        "polyline": " ".join(polyline_coords) if len(points) >= 2 else "",
        "bottom": int(bottom),
        "mid_y": int((top + bottom) / 2),
        "top": int(top),
    }


def _prepare_search_filters(name="", year=None, exam=None, university_id=None, page=1, *, require_directory_query=False):
    normalized = arabic_key(name)
    require(1 <= page <= 1000 and len(name) <= 150, 422)
    if university_id is not None:
        university_id = digits(university_id.strip()) or None
        if university_id is not None:
            require(re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", university_id), 422)
    if require_directory_query:
        require(len(normalized) >= 3 or exam is not None or university_id is not None, 422)
    if exam is not None:
        exam = digits(exam.strip())
        require(year is not None and re.fullmatch(r"[0-9]{1,32}", exam), 422)
    return normalized, university_id, exam


def _record_search_sql(scope):
    return f"""
        SELECT r.id,r.official_name,r.provenance,d.name AS department
        FROM faheem_mvp.academic_records r LEFT JOIN faheem_mvp.departments d ON d.code=r.department_code
        WHERE r.replaced_by IS NULL AND {scope}
        AND (%s::varchar IS NULL OR lower(r.university_id)=lower(%s))
        AND r.normalized_name LIKE %s AND (%s::bigint IS NULL OR EXISTS (
            SELECT 1 FROM faheem_mvp.yearly_exam_identities i WHERE i.academic_record_id=r.id
            AND i.academic_year_id=%s AND (%s::text IS NULL OR i.exam_number=%s)))
        AND (%s::bigint IS NULL OR EXISTS (
            SELECT 1 FROM faheem_mvp.current_grades g JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
            WHERE g.academic_record_id=r.id AND s.course_id=%s AND (%s::bigint IS NULL OR s.academic_year_id=%s)))
        ORDER BY (r.normalized_name=%s) DESC,r.normalized_name,r.id LIMIT %s OFFSET %s
    """


def record_search(account, name="", year=None, exam=None, course=None, university_id=None,
                  page=1, directory=False, *, session_token=None):
    require(config("academic_reads"), 503)
    if directory:
        require(is_policy_approved(config("record_directory_approval")), 403)
    normalized, university_id, exam = _prepare_search_filters(
        name, year, exam, university_id, page, require_directory_query=directory,
    )
    if directory:
        scope = "r.provenance='faculty'"
    else:
        scope = """r.id=(SELECT academic_record_id FROM faheem_mvp.academic_account_links
                         WHERE account_id=(SELECT account_id FROM request_account) AND ended_at IS NULL)"""
    rows = student_query(
        _record_search_sql(scope),
        (university_id, university_id, like_pattern(name) + "%", year, year, exam, exam,
         course, course, year, year, normalized, RECORD_SEARCH_PAGE_SIZE + 1,
         (page - 1) * RECORD_SEARCH_PAGE_SIZE),
        account=account, session_token=session_token,
    )
    fields = ("official_name", "department", "provenance") if directory else ("id", "official_name", "provenance")
    return {"items": [{key: row[key] for key in fields} for row in rows[:RECORD_SEARCH_PAGE_SIZE]],
            "page": page, "page_size": RECORD_SEARCH_PAGE_SIZE, "has_more": len(rows) > RECORD_SEARCH_PAGE_SIZE}


def visitor_directory_search(name="", year=None, exam=None, course=None, university_id=None, page=1):
    """Serve strictly redacted public directory cards only when both directory and visitor policies are approved."""
    require(config("academic_reads"), 503)
    require(
        is_policy_approved(config("record_directory_approval"))
        and is_policy_approved(config("visitor_directory_approval")),
        403, "VISITOR_DISCLOSURE_DISABLED",
    )
    normalized, university_id, exam = _prepare_search_filters(
        name, year, exam, university_id, page, require_directory_query=True,
    )
    rows = query(
        _record_search_sql("r.provenance='faculty'"),
        (university_id, university_id, like_pattern(name) + "%", year, year, exam, exam,
         course, course, year, year, normalized, RECORD_SEARCH_PAGE_SIZE + 1,
         (page - 1) * RECORD_SEARCH_PAGE_SIZE),
    )
    fields = ("official_name", "department", "provenance")
    return {"items": [{key: row[key] for key in fields} for row in rows[:RECORD_SEARCH_PAGE_SIZE]],
            "page": page, "page_size": RECORD_SEARCH_PAGE_SIZE, "has_more": len(rows) > RECORD_SEARCH_PAGE_SIZE}


def own_record_search(account, name="", year=None, exam=None, course=None, university_id=None):
    return record_search(account, name, year, exam, course, university_id=university_id)["items"]


def search_courses(value):
    if len(arabic_key(value)) < 2:
        return []
    return query("""
        SELECT DISTINCT c.id,c.name,c.original_study_year_id FROM faheem_mvp.course_aliases a
        JOIN faheem_mvp.courses c ON c.id=a.course_id WHERE a.normalized_alias LIKE %s ORDER BY c.name,c.id LIMIT 25
    """, (like_pattern(value) + "%",))


def _rule_in_scope(rule, academic_start_year, study_year, department):
    if "first_year" in rule:
        if academic_start_year is None or not (rule["first_year"] <= academic_start_year <= rule["last_year"]):
            return False
    if "study_years" in rule and study_year not in rule["study_years"]:
        return False
    if "departments" in rule and department not in rule["departments"]:
        return False
    return True


def _promotion_limit_for_period(rules, academic_start_year, study_year, department):
    default_limit = rules.get("_promotion_limit_default", rules["promotion_limit"])
    used_limit = rules["promotion_limit"]
    override_meta = rules.get("_promotion_override")
    if override_meta is None:
        for item in rules.get("promotion_overrides", ()):
            if item["academic_year"] != academic_start_year:
                continue
            if "study_years" in item and study_year not in item["study_years"]:
                continue
            if "departments" in item and department not in item["departments"]:
                continue
            used_limit = item["limit"]
            override_meta = {
                "prior_limit": default_limit,
                "override_limit": used_limit,
                "reason": item["reason"],
                "evidence_ref": item["authority_ref"],
                "policy_version": rules.get("_policy_version"),
            }
            break
    return used_limit, default_limit, override_meta


def calculate(results, rules, curriculum, complete, *, period_rules=None, overrides=None, study_year=None,
              previous_assistance=None, department=None, academic_start_year=None, completeness=None):
    def _sort_key(pair):
        idx, attempt = pair
        period_val = attempt.get("start_year") if attempt.get("start_year") is not None else attempt.get("academic_year_id")
        order_val = attempt.get("official_order")
        return (-(period_val if period_val is not None else 0), -(order_val if order_val is not None else 0), idx)

    ordered = sorted(enumerate(results), key=_sort_key)
    grouped_eligible = defaultdict(list)
    attempts_history = defaultdict(list)
    counts = Counter()
    missing_policy = False
    ambiguous_policy = False
    ambiguous_order_courses = []

    for _, attempt in ordered:
        course = attempt["course_id"]
        mark = attempt["final_mark"]
        missing_reason = attempt.get("missing_reason")
        applicable = rules if period_rules is None else period_rules.get(attempt.get("academic_year_id"))
        history_entry = {
            "scope_id": attempt.get("scope_id"),
            "source_revision_id": attempt.get("source_revision_id"),
            "publication_version": attempt.get("publication_version"),
            "academic_year_id": attempt.get("academic_year_id"),
            "academic_year": attempt.get("academic_year"),
            "start_year": attempt.get("start_year"),
            "exam_session_id": attempt.get("exam_session_id"),
            "session": attempt.get("session"),
            "official_order": attempt.get("official_order"),
            "study_year": attempt["study_year"],
            "mark": mark,
            "missing_reason": missing_reason,
            "eligible": False,
            "selected": False,
            "outcome": None,
        }
        if not applicable or applicable.get("_conflict"):
            missing_policy = True
            if applicable and applicable.get("_conflict"):
                ambiguous_policy = True
            attempts_history[course].append(history_entry)
            continue
        order = attempt.get("official_order")
        if order not in applicable["eligible_session_orders"]:
            attempts_history[course].append(history_entry)
            continue
        absent_mode = applicable.get("absent_handling") or ("pending" if applicable["include_missing_attempts"] else "exclude")
        if mark is None:
            if missing_reason == "absent":
                if absent_mode == "exclude":
                    attempts_history[course].append(history_entry)
                    continue
                base_outcome = "failed" if absent_mode == "fail" else "pending"
            elif applicable["include_missing_attempts"]:
                base_outcome = "pending"
            else:
                attempts_history[course].append(history_entry)
                continue
        else:
            base_outcome = "passed" if mark >= applicable["pass_mark"] else "failed"

        history_entry["eligible"] = True
        history_entry["outcome"] = base_outcome
        counts[course] += 1
        attempts_history[course].append(history_entry)
        period_key = attempt.get("start_year") if attempt.get("start_year") is not None else attempt.get("academic_year_id")
        grouped_eligible[course].append(((period_key, order), attempt, applicable, base_outcome, history_entry))

    courses = {}
    effective_course_details = {}
    selected_scopes = {}
    actual_pass_periods = {}
    for course, eligible_rows in grouped_eligible.items():
        if eligible_rows[0][0][1] is None or (len(eligible_rows) > 1 and eligible_rows[0][0] == eligible_rows[1][0]):
            ambiguous_order_courses.append(course)
            continue
        _, attempt, applicable, outcome, history_entry = eligible_rows[0]
        scope = attempt.get("scope_id")
        mark = attempt["final_mark"]
        if outcome == "failed" and scope is not None and (previous_assistance or {}).get(course) == scope:
            outcome = "passed_assistance"
        history_entry["selected"] = True
        history_entry["outcome"] = outcome
        selected_scopes[course] = scope
        courses[course] = {"study_year": attempt["study_year"], "mark": mark, "outcome": outcome}
        effective_course_details[course] = {
            "scope_id": scope,
            "source_revision_id": attempt.get("source_revision_id"),
            "publication_version": attempt.get("publication_version"),
            "academic_year_id": attempt.get("academic_year_id"),
            "academic_year": attempt.get("academic_year"),
            "start_year": attempt.get("start_year"),
            "exam_session_id": attempt.get("exam_session_id"),
            "session": attempt.get("session"),
            "official_order": attempt.get("official_order"),
            "study_year": attempt["study_year"],
            "mark": mark,
            "missing_reason": attempt.get("missing_reason"),
            "outcome": outcome,
            "policy_version": applicable.get("_policy_version"),
            "policy_authority_ref": applicable.get("_policy_authority_ref"),
        }

    never = [course for course in curriculum if not counts[course]]
    failed = {course: row for course, row in courses.items() if row["outcome"] == "failed"}
    pending = any(row["outcome"] == "pending" for row in courses.values())

    completeness_defects = list((completeness or {}).get("defects", []))
    if not curriculum and "CURRICULUM_MISSING" not in completeness_defects:
        completeness_defects.append("CURRICULUM_MISSING")
    if never and "CURRICULUM_COURSES_UNATTEMPTED" not in completeness_defects:
        completeness_defects.append("CURRICULUM_COURSES_UNATTEMPTED")
    if pending and "INCOMPLETE_ATTEMPTS" not in completeness_defects:
        completeness_defects.append("INCOMPLETE_ATTEMPTS")

    blocked = bool(missing_policy or ambiguous_policy or ambiguous_order_courses or (completeness and completeness.get("blocked")))
    ready = bool(complete and curriculum and not never and not pending and not blocked)
    blocking_reason = None
    if blocked:
        if ambiguous_order_courses:
            blocking_reason = "OFFICIAL_ORDER_AMBIGUOUS"
        elif ambiguous_policy:
            blocking_reason = "POLICY_AUTHORITY_CONFLICT"
        elif completeness and completeness.get("blocking_reason"):
            blocking_reason = completeness["blocking_reason"]
        elif missing_policy:
            blocking_reason = "POLICY_AUTHORITY_MISSING"

    readiness_state = "blocked" if blocked else ("ready" if ready else "pending")
    state = "blocked" if blocked else ("evaluated" if ready else "pending")

    applied_authority = None
    applied_assistance_scope = None
    assisted_now = False
    if ready:
        ordered_assistance = sorted(
            enumerate(rules["assistance"]),
            key=lambda pair: (-pair[1].get("precedence", 100), pair[0]),
        )
        for _, rule in ordered_assistance:
            if not _rule_in_scope(rule, academic_start_year, study_year, department):
                continue
            matching = [course for course, row in failed.items()
                        if row["mark"] is not None and row["mark"] == rule["candidate_mark"]]
            if len(failed) == rule["outstanding"] and len(matching) == rule["courses"]:
                for course in matching:
                    courses[course]["outcome"] = "passed_assistance"
                    if course in effective_course_details:
                        effective_course_details[course]["outcome"] = "passed_assistance"
                    for item in attempts_history.get(course, ()):
                        if item["selected"]:
                            item["outcome"] = "passed_assistance"
                    failed.pop(course)
                applied_authority = rule.get("authority_ref") or rules.get("_policy_authority_ref")
                applied_assistance_scope = rule.get("scope", "standard")
                assisted_now = True
                break

    for course, detail in effective_course_details.items():
        if detail["outcome"].startswith("passed"):
            actual_pass_periods[course] = {
                "academic_year_id": detail["academic_year_id"],
                "academic_year": detail["academic_year"],
                "start_year": detail["start_year"],
                "session": detail["session"],
                "official_order": detail["official_order"],
                "original_study_year": detail["study_year"],
            }

    accepted = [row for row in courses.values() if row["outcome"].startswith("passed") and row["mark"] is not None]
    carried = set(failed)
    for course, include in (overrides or {}).items():
        if include:
            carried.add(course)
        else:
            carried.discard(course)

    promotion_limit_used, promotion_limit_default, promotion_override = _promotion_limit_for_period(
        rules, academic_start_year, study_year, department
    )

    promotion = None
    academic_outcome = None
    assistance_status = None
    carry_status = None
    if ready:
        if not carried:
            promotion = "pass"
            academic_outcome = "passed_with_assistance" if assisted_now else "passed"
            carry_status = "none"
        elif len(carried) <= promotion_limit_used:
            promotion = "promoted"
            academic_outcome = "promoted"
            carry_status = "within_limit"
        else:
            promotion = "fail"
            academic_outcome = "failed"
            carry_status = "exceeds_limit"
        assistance_status = f"applied_{applied_assistance_scope}" if assisted_now else "not_applicable"

    annual_decimals = {year: _decimal_mean([row["mark"] for row in accepted if row["study_year"] == year]) for year in range(1, 6)}
    annual = {year: format_percentage(val, include_symbol=False) for year, val in annual_decimals.items()}
    annual_percentages = {year: format_percentage(val) for year, val in annual_decimals.items()}
    cumulative_decimal = _decimal_mean([row["mark"] for row in accepted])
    cumulative = format_percentage(cumulative_decimal, include_symbol=False)
    cumulative_percentage = format_percentage(cumulative_decimal)

    supplementary = rules.get("supplementary")
    supp_in_scope = bool(ready and supplementary and _rule_in_scope(supplementary, academic_start_year, study_year, department))
    if supplementary and ready and "study_years" in supplementary:
        # Preserve prior behavior where study_year outside supplementary returns False when rule applies to year/dept.
        supp_year_dept = True
        if "first_year" in supplementary:
            supp_year_dept = academic_start_year is not None and supplementary["first_year"] <= academic_start_year <= supplementary["last_year"]
        if supp_year_dept and "departments" in supplementary:
            supp_year_dept = department in supplementary["departments"]
        if supp_year_dept:
            supp_eligible = bool(supplementary["min_outstanding"] <= len(carried) <= supplementary["max_outstanding"]
                                 and study_year in supplementary["study_years"])
            supplementary_status = "eligible" if supp_eligible else "not_eligible"
        else:
            supp_eligible = None
            supplementary_status = None
    else:
        supp_eligible = None
        supplementary_status = None

    graduation = rules.get("graduation")
    if graduation and ready:
        grad_year_dept = True
        if "first_year" in graduation:
            grad_year_dept = academic_start_year is not None and graduation["first_year"] <= academic_start_year <= graduation["last_year"]
        if grad_year_dept and "departments" in graduation:
            grad_year_dept = department in graduation["departments"]
        if grad_year_dept:
            min_cum = graduation.get("min_cumulative")
            max_carried = graduation.get("max_carried", 0)
            grad_eligible = bool(
                study_year == graduation["final_study_year"]
                and len(failed) == 0
                and len(carried) <= max_carried
                and all(course in courses and courses[course]["outcome"].startswith("passed") for course in curriculum)
                and (min_cum is None or (cumulative_decimal is not None and cumulative_decimal >= Decimal(str(min_cum))))
            )
            graduation_status = "eligible" if grad_eligible else "not_eligible"
        else:
            grad_eligible = None
            graduation_status = None
    else:
        grad_eligible = None
        graduation_status = None

    eligible_marks = [row["mark"] for row in courses.values() if row["mark"] is not None]
    extrema = {
        "highest": max(eligible_marks, default=None),
        "lowest": min(eligible_marks, default=None),
        "per_study_year": {
            year: {
                "highest": max([row["mark"] for row in courses.values() if row["study_year"] == year and row["mark"] is not None], default=None),
                "lowest": min([row["mark"] for row in courses.values() if row["study_year"] == year and row["mark"] is not None], default=None),
            }
            for year in range(1, 6)
        },
    }
    chart = {
        "annual": [
            {
                "study_year": year,
                "average": annual[year],
                "percentage": annual_percentages[year],
                "courses": sum(1 for row in accepted if row["study_year"] == year),
                "available": annual[year] is not None,
            }
            for year in range(1, 6)
        ],
        "cumulative": {
            "average": cumulative,
            "percentage": cumulative_percentage,
            "courses": len(accepted),
            "available": cumulative is not None,
        },
    }
    source_revisions = sorted({detail["source_revision_id"] for detail in effective_course_details.values()
                               if detail.get("source_revision_id") is not None})

    return {
        "state": state,
        "readiness_state": readiness_state,
        "completeness_defects": completeness_defects,
        "blocking_reason": blocking_reason,
        "ambiguous_order_courses": sorted(ambiguous_order_courses),
        "effective_courses": courses,
        "effective_course_details": effective_course_details,
        "actual_pass_periods": actual_pass_periods,
        "attempts_history": dict(attempts_history),
        "attempt_counts": dict(counts),
        "never_attempted": never,
        "outstanding_courses": list(failed),
        "assisted_attempts": {course: selected_scopes[course] for course, row in courses.items()
                              if row["outcome"] == "passed_assistance" and selected_scopes[course] is not None},
        "carried_courses": sorted(carried),
        "missing_period_policy": missing_policy,
        "ambiguous_period_policy": ambiguous_policy,
        "assistance_authority": applied_authority,
        "assistance_scope": applied_assistance_scope,
        "assistance_status": assistance_status,
        "academic_outcome": academic_outcome,
        "carry_status": carry_status,
        "promotion_limit_used": promotion_limit_used,
        "promotion_limit_default": promotion_limit_default,
        "promotion_override": promotion_override,
        "annual": annual,
        "annual_percentages": annual_percentages,
        "cumulative": cumulative,
        "cumulative_percentage": cumulative_percentage,
        "extrema": extrema,
        "chart": chart,
        "source_revisions": source_revisions,
        "promotion": promotion,
        "supplementary_eligible": supp_eligible,
        "supplementary_status": supplementary_status,
        "supplementary_authority": supplementary.get("authority_ref") if supplementary else None,
        "graduation_eligible": grad_eligible,
        "graduation_status": graduation_status,
        "graduation_authority": graduation.get("authority_ref") if graduation else None,
        "policy_decree_text": rules.get("_policy_decree_text"),
    }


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
        SELECT g.academic_record_id,g.scope_id,g.publication_version,g.final_mark,g.missing_reason,g.source_revision_id,
               s.course_id,s.academic_year_id,s.exam_session_id,
               c.original_study_year_id AS study_year,y.start_year,y.label AS academic_year,
               e.label AS session,e.official_order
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
        ), active_policies AS (
            SELECT id,version,first_year,last_year,rules,authority_ref,citation,decree_text,
                   effective_from,effective_to,departments,study_years,precedence
            FROM faheem_mvp.academic_policies
            WHERE activated_at IS NOT NULL AND superseded_at IS NULL
        ), active_overrides AS (
            SELECT academic_year_id,id,policy_id,prior_limit,override_limit,study_years,departments,
                   signer,reason,evidence_ref,retroactive,retroactivity_authority_ref,created_at
            FROM faheem_mvp.promotion_limit_overrides
            WHERE revoked_at IS NULL
        )
        SELECT r.academic_record_id,y.id,y.start_year,y.label AS academic_year,
               e.study_year_id,e.completeness_ref,e.confirmed_at,
               EXISTS (SELECT 1 FROM faheem_mvp.exam_sessions es WHERE es.academic_year_id=y.id) AS has_calendar,
               COALESCE((SELECT json_agg(row_to_json(p) ORDER BY p.precedence DESC, p.id)
                         FROM active_policies p WHERE y.start_year BETWEEN p.first_year AND p.last_year), '[]'::json) AS policies,
               COALESCE((SELECT json_agg(row_to_json(o) ORDER BY o.id DESC)
                         FROM active_overrides o WHERE o.academic_year_id=y.id), '[]'::json) AS promotion_overrides
        FROM record_years r JOIN faheem_mvp.academic_years y ON y.id=r.academic_year_id
        LEFT JOIN faheem_mvp.year_end_inputs e ON e.academic_year_id=y.id AND e.academic_record_id=r.academic_record_id
        ORDER BY r.academic_record_id,y.start_year
    """, (records, records)))
    curricula = _by_record(query("""
        SELECT r.id AS academic_record_id,r.department_code,c.id,c.original_study_year_id FROM faheem_mvp.academic_records r
        LEFT JOIN faheem_mvp.curriculum_courses p ON p.department_code=r.department_code
        LEFT JOIN faheem_mvp.courses c ON c.id=p.course_id
        WHERE r.id=ANY(%s::bigint[]) ORDER BY r.id,c.id
    """, (records,)))
    enrollments = _by_record(query("""
        SELECT a.academic_record_id,a.scope_id,s.academic_year_id,s.state AS scope_state
        FROM faheem_mvp.assessment_enrollments a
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
            JOIN faheem_mvp.derived_academic_states d ON d.academic_record_id=p.academic_record_id
            WHERE old.academic_record_id=p.academic_record_id AND d.input_revision=p.input_revision
              AND old.input_revision<>p.input_revision
              AND NOT EXISTS (SELECT 1 FROM evaluated e WHERE e.academic_record_id=old.academic_record_id
                AND e.academic_year_id=old.academic_year_id)
        )
        UPDATE faheem_mvp.derived_academic_states d SET computed_revision=p.input_revision,
            input_fingerprint=p.fingerprint,result=p.result,computed_at=now()
        FROM projections p WHERE d.academic_record_id=p.academic_record_id AND d.input_revision=p.input_revision
    """, (json_value(evaluated),))
    return records


def _resolve_period_policy(period, department, study_year):
    policies = period.get("policies") or []
    matching = [
        p for p in policies
        if (p.get("departments") is None or (department is not None and department in p["departments"]))
        and (p.get("study_years") is None or (study_year is not None and study_year in p["study_years"]))
    ]
    if matching:
        top = max(p["precedence"] for p in matching)
        winners = [p for p in matching if p["precedence"] == top]
        if len(winners) > 1:
            return None, "POLICY_AUTHORITY_CONFLICT"
        return winners[0], None
    if study_year is None and any(
        p.get("departments") is None or (department is not None and department in p["departments"])
        for p in policies
    ):
        return None, "YEAR_END_INPUT_PENDING"
    return None, "POLICY_AUTHORITY_MISSING"


def _evaluate_period_rules(chosen, period, department, study_year):
    base_rules = chosen["rules"]
    effective = {
        **base_rules,
        "_policy_version": chosen["version"],
        "_policy_authority_ref": chosen.get("citation") or chosen["authority_ref"],
        "_policy_decree_text": chosen.get("decree_text"),
        "_promotion_limit_default": base_rules["promotion_limit"],
    }
    for ov in period.get("promotion_overrides") or ():
        if ov["policy_id"] != chosen["id"]:
            continue
        if ov.get("departments") is not None and (department is None or department not in ov["departments"]):
            continue
        if ov.get("study_years") is not None and (study_year is None or study_year not in ov["study_years"]):
            continue
        effective["promotion_limit"] = ov["override_limit"]
        effective["_promotion_override"] = {
            "id": ov["id"],
            "prior_limit": ov["prior_limit"],
            "override_limit": ov["override_limit"],
            "signer": ov["signer"],
            "reason": ov["reason"],
            "evidence_ref": ov["evidence_ref"],
            "policy_version": chosen["version"],
            "retroactive": ov["retroactive"],
            "retroactivity_authority_ref": ov["retroactivity_authority_ref"],
        }
        break
    return effective


def _evaluate_record(projection, results, periods, profile, enrollment, overrides):
    department = profile[0]["department_code"]
    curriculum = [{"id": row["id"], "original_study_year_id": row["original_study_year_id"]}
                  for row in profile if row["id"] is not None]
    numeric_scopes = {row["scope_id"] for row in results if row["final_mark"] is not None}
    absent_scopes = {row["scope_id"] for row in results if row.get("missing_reason") == "absent"}

    resolved_policies = {}
    period_rules = {}
    for period in periods:
        chosen, issue = _resolve_period_policy(period, department, period["study_year_id"])
        resolved_policies[period["id"]] = (chosen, issue)
        if chosen is not None:
            period_rules[period["id"]] = _evaluate_period_rules(chosen, period, department, period["study_year_id"])
        elif issue == "POLICY_AUTHORITY_CONFLICT":
            period_rules[period["id"]] = {"_conflict": True}
        else:
            period_rules[period["id"]] = None

    revision = projection["input_revision"]
    result = {"state": "blocked", "readiness_state": "blocked", "blocking_reason": "POLICY_AUTHORITY_MISSING"}
    assistance = {}
    evaluated_periods = []
    for period in periods:
        period_id, study_year = period["id"], period["study_year_id"]
        chosen, issue = resolved_policies[period_id]
        chosen_id = chosen["id"] if chosen else None
        if chosen is not None:
            effective_rules = period_rules[period_id]
            settled_scopes = set(numeric_scopes)
            if (effective_rules.get("absent_handling") == "fail"):
                settled_scopes |= absent_scopes
            period_enrollments = [row for row in enrollment if row["academic_year_id"] == period_id]
            expected = {row["scope_id"] for row in period_enrollments}
            scope_states = {row["scope_id"]: row["scope_state"] for row in period_enrollments}
            defects = []
            if not period["has_calendar"]:
                defects.append("CALENDAR_INCOMPLETE")
            if not period["completeness_ref"]:
                defects.append("YEAR_END_INPUT_PENDING")
            if not expected:
                defects.append("ENROLLMENT_MISSING")
            elif any(scope_states.get(sid) != "published" or sid not in settled_scopes for sid in expected):
                defects.append("ENROLLED_MARKS_PENDING")
            complete = bool(period["has_calendar"] and period["completeness_ref"] and expected and not (
                any(scope_states.get(sid) != "published" or sid not in settled_scopes for sid in expected)
            ))
            selected = [row for row in results if row["start_year"] <= period["start_year"]]
            effective_curriculum = [row["id"] for row in curriculum if row["original_study_year_id"] <= (study_year or 5)]
            active = {row["course_id"]: row["is_carried"] for row in overrides
                      if row["academic_year_id"] == period_id and row["policy_id"] == chosen_id}
            result = calculate(
                selected,
                effective_rules,
                effective_curriculum,
                complete,
                period_rules=period_rules,
                overrides=active,
                study_year=study_year,
                previous_assistance=assistance,
                department=department,
                academic_start_year=period["start_year"],
                completeness={"defects": defects, "confirmed_at": period["confirmed_at"]},
            )
            assistance = result["assisted_attempts"]
            result["policy_version"] = chosen["version"]
            result["policy_authority_ref"] = chosen["authority_ref"]
            result["policy_citation"] = chosen.get("citation") or chosen["authority_ref"]
            result["policy_decree_text"] = chosen.get("decree_text")
            result["input_revision"] = revision
            result["completeness_confirmed_at"] = period["confirmed_at"]
        elif issue == "YEAR_END_INPUT_PENDING":
            result = {
                "state": "pending",
                "readiness_state": "pending",
                "completeness_defects": ["YEAR_END_INPUT_PENDING"],
                "blocking_reason": None,
                "input_revision": revision,
                "policy_version": None,
            }
        else:
            result = {
                "state": "blocked",
                "readiness_state": "blocked",
                "completeness_defects": [],
                "blocking_reason": issue,
                "authority_state": "conflict" if issue == "POLICY_AUTHORITY_CONFLICT" else "unavailable",
                "input_revision": revision,
                "policy_version": None,
            }
        evaluated_periods.append({"academic_year_id": period_id, "policy_id": chosen_id, "result": result})
    fingerprint = digest(encoded([revision, periods, curriculum, enrollment, overrides, results]))
    return {"academic_record_id": projection["academic_record_id"], "input_revision": revision,
            "fingerprint": fingerprint, "result": result, "periods": evaluated_periods}


@transaction.atomic
def set_carried_override(actor, record, year, course, carried, reason, evidence):
    from .admin_access import allows

    require(allows(actor, "policy"), 403)
    require(config("policy_activation"), 503)
    require(EVIDENCE.fullmatch(evidence) and re.fullmatch(r"[A-Z0-9_]{3,60}", reason), 422)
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
        return None
    entry = insert("carried_course_overrides", {"academic_record_id": record, "academic_year_id": year,
        "course_id": course, "policy_id": active["policy_id"], "was_carried": previous, "is_carried": carried,
        "signer": actor, "evidence_ref": evidence, "reason": reason}, returning="id")
    invalidate(record)
    emit("CarriedCourseOverrideChanged", f"carried-override:{entry}", {"record_ids": [record]})
    audit("carried_course_override_changed", actor, entry, evidence)
    return entry


_RANKING_BOARD_LABELS = {
    "overall": "الترتيب العام",
    "study_year": "ترتيب السنة الدراسية",
    "department": "ترتيب القسم",
    "course": "ترتيب المقرر والدورة",
}

_RANKING_FRESHNESS_LABELS = {
    "ready": "النتائج المعروضة معتمدة ومحدّثة وفق آخر نشر.",
    "updating": "الترتيب قيد التحديث. تظهر النتائج الجاهزة حالياً فقط.",
    "pending": "النتائج الرسمية قيد الانتظار.",
    "empty": "لا يتوفر ترتيب معتمد لهذا النطاق.",
}

_RANKING_DISCLOSURE_LABEL = "يُعرض برمز تعريفي مخفي الهوية دون كشف الأسماء أو الأرقام الجامعية."


def _ranking_boards():
    raw = config("ranking_boards")
    if not raw:
        return {"overall", "study_year", "department", "course"}
    return {str(item).strip().lower() for item in raw if str(item).strip()}


def _ranking_department_years():
    years = sorted({int(y) for y in (config("ranking_department_years") or [4, 5]) if 1 <= int(y) <= 5})
    return years or [4, 5]


def _ranking_top_limit():
    return max(1, min(200, int(config("ranking_top_limit") or 50)))


def ranking_wording(scope, state, *, limit=50, total_eligible=0, truncated=False):
    return {
        "board": _RANKING_BOARD_LABELS.get(scope, scope),
        "ties": "الدرجات المتساوية تشترك في المرتبة.",
        "disclosure": _RANKING_DISCLOSURE_LABEL,
        "freshness": _RANKING_FRESHNESS_LABELS.get(state, _RANKING_FRESHNESS_LABELS["empty"]),
        "limit": (
            f"يُعرض أفضل {limit} مرتبة من أصل {total_eligible} مؤهلاً."
            if truncated
            else f"الحد الأعلى للعرض: {limit} مرتبة."
        ),
    }


def ranking_enabled(scope=None):
    base = bool(
        config("academic_reads")
        and config("ranking_approval")
        and config("ranking_ties") == "competition"
        and (config("ranking_disclosure") or "pseudonymous") == "pseudonymous"
    )
    if not base:
        return False
    if scope is not None:
        return scope in _ranking_boards()
    return True


def ranking_choices(scope):
    require(ranking_enabled(scope), 503)
    if scope == "course":
        return {"publications": query("""
            SELECT s.id,c.name AS course,y.label AS academic_year,e.label AS session
            FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.courses c ON c.id=s.course_id
            JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
            JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
            WHERE s.state='published' ORDER BY y.start_year DESC,c.name,e.official_order,s.id
        """)}
    if scope in {"study_year", "department"}:
        dept_years = _ranking_department_years()
        choices = {"academic_years": query("SELECT start_year,label FROM faheem_mvp.academic_years ORDER BY start_year DESC"),
                   "study_years": dept_years if scope == "department" else range(1, 6)}
        if scope == "department":
            choices["departments"] = query("SELECT code,name FROM faheem_mvp.departments ORDER BY name,code")
        return choices
    return {}


def _course_ranking(scope_id, *, limit=50):
    return _ranked_rows("""
        SELECT s.id,s.state AS publication_state,s.version AS publication_version,s.committed_at AS published_at,
               c.name AS course,y.start_year AS academic_start_year,y.label AS academic_year,e.label AS session,
               (a.scope_id IS NOT NULL) AS publication_updating
        FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.courses c ON c.id=s.course_id
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
        LEFT JOIN faheem_mvp.publication_activity a ON a.scope_id=s.id WHERE s.id=%s
    """, """
        SELECT r.id,g.final_mark::numeric AS score,b.published_at AS computed_at,FALSE AS stale,NULL::text AS evaluated_policy,
               ARRAY[g.source_revision_id]::bigint[] AS source_revisions
        FROM board b JOIN faheem_mvp.current_grades g ON g.scope_id=b.id
        JOIN faheem_mvp.academic_records r ON r.id=g.academic_record_id
        WHERE b.publication_state='published' AND r.provenance='faculty' AND r.replaced_by IS NULL
    """, (scope_id,), limit=limit)


def _cohort_ranking(study_year, academic_start_year, department, *, limit=50):
    return _ranked_rows("""
        SELECT target.study_year,target.department_code,dep.name AS department,COALESCE(y.start_year,target.academic_start_year)
               AS academic_start_year,y.label AS academic_year,
               CASE WHEN (SELECT count(*) FROM faheem_mvp.academic_policies p
                          WHERE p.activated_at IS NOT NULL AND p.superseded_at IS NULL
                            AND y.start_year BETWEEN p.first_year AND p.last_year
                            AND (target.department_code IS NULL OR p.departments IS NULL OR target.department_code = ANY(p.departments))
                            AND (p.study_years IS NULL OR target.study_year = ANY(p.study_years)))=1
                    THEN (SELECT p.version FROM faheem_mvp.academic_policies p
                          WHERE p.activated_at IS NOT NULL AND p.superseded_at IS NULL
                            AND y.start_year BETWEEN p.first_year AND p.last_year
                            AND (target.department_code IS NULL OR p.departments IS NULL OR target.department_code = ANY(p.departments))
                            AND (p.study_years IS NULL OR target.study_year = ANY(p.study_years)) LIMIT 1)
               END AS policy_version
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
    """, """
        SELECT r.id,
               CASE WHEN pol.active_policy IS NOT NULL AND NOT pol.ambiguous AND e.policy_id=pol.active_policy
                         AND e.result->>'state'='evaluated'
                    THEN ((e.result->'annual')->>b.study_year::text)::numeric END AS score,
               e.computed_at,
               (pol.ambiguous OR (pol.active_policy IS NOT NULL AND (d.academic_record_id IS NULL
                    OR d.computed_revision IS DISTINCT FROM d.input_revision
                    OR e.input_revision IS DISTINCT FROM d.input_revision
                    OR e.policy_id IS DISTINCT FROM pol.active_policy))) AS stale,
               pol.active_policy_version AS evaluated_policy,
               COALESCE(ARRAY(SELECT (jsonb_array_elements_text(e.result->'source_revisions'))::bigint),
                        ARRAY[]::bigint[]) AS source_revisions
        FROM board b JOIN faheem_mvp.academic_years y ON y.start_year=b.academic_start_year
        JOIN faheem_mvp.year_end_inputs h ON h.academic_year_id=y.id AND h.study_year_id=b.study_year
        JOIN faheem_mvp.yearly_exam_identities i ON i.academic_year_id=h.academic_year_id
          AND i.academic_record_id=h.academic_record_id
        JOIN faheem_mvp.academic_records r ON r.id=h.academic_record_id
        LEFT JOIN LATERAL (
            WITH matched AS (
                SELECT p.id,p.version,p.precedence
                FROM faheem_mvp.academic_policies p
                WHERE p.activated_at IS NOT NULL AND p.superseded_at IS NULL
                  AND b.academic_start_year BETWEEN p.first_year AND p.last_year
                  AND (p.departments IS NULL OR r.department_code = ANY(p.departments))
                  AND (p.study_years IS NULL OR h.study_year_id = ANY(p.study_years))
                ORDER BY p.precedence DESC,p.id
            )
            SELECT (SELECT id FROM matched LIMIT 1) AS active_policy,
                   (SELECT version FROM matched LIMIT 1) AS active_policy_version,
                   (SELECT count(*) > 1 AND min(precedence) = max(precedence)
                    FROM (SELECT precedence FROM matched LIMIT 2) top_two) AS ambiguous
        ) pol ON TRUE
        LEFT JOIN faheem_mvp.derived_academic_states d ON d.academic_record_id=r.id
        LEFT JOIN faheem_mvp.annual_academic_evaluations e ON e.academic_record_id=r.id AND e.academic_year_id=y.id
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
          AND (b.department_code IS NULL OR r.department_code=b.department_code)
    """, (study_year, academic_start_year, department), limit=limit)


def _overall_ranking(*, limit=50):
    return _ranked_rows("SELECT TRUE AS overall", """
        SELECT r.id,
               CASE WHEN d.result->>'state'='evaluated' AND p.id IS NOT NULL
                    THEN (d.result->>'cumulative')::numeric END AS score,
               d.computed_at,
               (d.computed_revision IS DISTINCT FROM d.input_revision
                OR (d.result IS NOT NULL AND d.result->>'policy_version' IS NOT NULL AND p.id IS NULL)) AS stale,
               p.version AS evaluated_policy,
               COALESCE(ARRAY(SELECT (jsonb_array_elements_text(d.result->'source_revisions'))::bigint),
                        ARRAY[]::bigint[]) AS source_revisions
        FROM faheem_mvp.derived_academic_states d JOIN faheem_mvp.academic_records r ON r.id=d.academic_record_id
        LEFT JOIN faheem_mvp.academic_policies p ON p.version=d.result->>'policy_version'
            AND p.activated_at IS NOT NULL AND p.superseded_at IS NULL
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
    """, (), limit=limit)


def _ranked_rows(board_sql, candidates_sql, parameters, *, limit=50):
    return query(f"""
        WITH board AS ({board_sql}), candidates AS ({candidates_sql}), ranked AS (
            SELECT id,score,computed_at,rank() OVER (ORDER BY score DESC) AS position
            FROM candidates WHERE score IS NOT NULL AND NOT stale ORDER BY score DESC,id LIMIT %s
        ), revisions AS (
            SELECT DISTINCT rev FROM candidates c CROSS JOIN LATERAL unnest(c.source_revisions) AS rev
            WHERE c.score IS NOT NULL AND NOT c.stale
        ), freshness AS (
            SELECT COALESCE(bool_or(stale),FALSE) AS evaluations_updating,
                   count(*) FILTER (WHERE score IS NOT NULL AND NOT stale) AS total_eligible,
                   max(computed_at) FILTER (WHERE score IS NOT NULL AND NOT stale) AS evaluated_at,
                   array_agg(DISTINCT evaluated_policy ORDER BY evaluated_policy)
                       FILTER (WHERE score IS NOT NULL AND NOT stale AND evaluated_policy IS NOT NULL) AS evaluated_policies,
                   COALESCE((SELECT array_agg(rev ORDER BY rev) FROM revisions), ARRAY[]::bigint[]) AS source_revisions
            FROM candidates
        )
        SELECT board.*,freshness.*,ranked.id AS ranked_record,ranked.score,ranked.computed_at,ranked.position
        FROM board CROSS JOIN freshness LEFT JOIN ranked ON TRUE ORDER BY ranked.position,ranked.id
    """, (*parameters, limit))


def ranking_board(scope, key):
    require(scope in _RANKING_BOARD_LABELS, 422)
    require(ranking_enabled(scope), 503)
    top_limit = _ranking_top_limit()
    key = digits(key)
    if scope == "course":
        require(re.fullmatch(r"[0-9]{1,19}", key) and 0 < int(key) < 2**63, 422)
        key = str(int(key))
        rows = _course_ranking(int(key), limit=top_limit)
    elif scope in {"study_year", "department"}:
        department = None
        cohort = key
        if scope == "department":
            department, _, cohort = key.partition("/")
            require(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", department), 422)
        year, separator, start_year = cohort.partition("/")
        allowed_years = {str(y) for y in _ranking_department_years()} if department else {"1", "2", "3", "4", "5"}
        require(year in allowed_years, 422)
        require(not separator or (re.fullmatch(r"[0-9]{4}", start_year) and 1900 <= int(start_year) <= 2200), 422)
        rows = _cohort_ranking(int(year), int(start_year) if separator else None, department, limit=top_limit)
        if rows[0]["academic_start_year"] is not None:
            key = f"{year}/{rows[0]['academic_start_year']}"
            if department:
                key = f"{department}/{key}"
    else:
        require(scope == "overall" and not key, 422)
        rows = _overall_ranking(limit=top_limit)

    context = rows[0] if rows else {}
    items = [{"participant": hmac.digest(settings.SECRET_KEY.encode(), f"{scope}|{key}|{row['ranked_record']}".encode(),
                                        "sha256").hex()[:12], "position": row["position"],
              "score": format_percentage(row["score"], include_symbol=False),
              "computed_at": row["computed_at"]} for row in rows if row["ranked_record"] is not None]
    if context.get("evaluations_updating") or context.get("publication_updating"):
        state = "updating"
    elif context.get("publication_state") == "pending":
        state = "pending"
    else:
        state = "ready" if items else "empty"
    fields = ("study_year", "department", "academic_start_year", "academic_year", "course", "session", "publication_version")
    policy_versions = ([context["policy_version"]] if context.get("policy_version")
                       else context.get("evaluated_policies") or [])
    source_revisions = list(context.get("source_revisions") or [])
    total_eligible = int(context.get("total_eligible") or 0)
    truncated = total_eligible > len(items)
    disclosure = config("ranking_disclosure") or "pseudonymous"
    return {"scope": scope, "key": key, "state": state, "ties": "competition", "disclosure": disclosure,
            "limit": top_limit, "total_eligible": total_eligible, "truncated": truncated,
            "wording": ranking_wording(scope, state, limit=top_limit, total_eligible=total_eligible, truncated=truncated),
            "items": items,
            "context": {field: context[field] for field in fields if context.get(field) is not None},
            "policy_versions": policy_versions,
            "eligibility_inputs": {
                "policy_versions": policy_versions,
                "source_revisions": source_revisions,
                "provenance_digest": digest(encoded([policy_versions, source_revisions])),
            },
            "as_of": context.get("published_at") or context.get("evaluated_at")}


def rankings(scope, key):
    return ranking_board(scope, key)["items"]


class Assistance(s.Serializer):
    outstanding = s.IntegerField(min_value=1, max_value=20)
    candidate_mark = s.IntegerField(min_value=0, max_value=99)
    courses = s.IntegerField(min_value=1, max_value=20)
    scope = s.ChoiceField(choices=["standard", "exceptional"], required=False)
    precedence = s.IntegerField(min_value=1, max_value=1000, required=False)
    authority_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z", required=False)
    first_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    last_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    study_years = s.ListField(child=s.IntegerField(min_value=1, max_value=5), min_length=1, max_length=5, required=False)
    departments = s.ListField(child=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z"), min_length=1, max_length=30, required=False)
    decree_clause = s.CharField(max_length=500, required=False, allow_blank=True)


class PromotionRuleOverride(s.Serializer):
    academic_year = s.IntegerField(min_value=1900, max_value=2200)
    limit = s.IntegerField(min_value=0, max_value=20)
    reason = s.RegexField(r"\A[A-Z_]{3,60}\Z")
    authority_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z")
    study_years = s.ListField(child=s.IntegerField(min_value=1, max_value=5), min_length=1, max_length=5, required=False)
    departments = s.ListField(child=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z"), min_length=1, max_length=30, required=False)
    decree_clause = s.CharField(max_length=500, required=False, allow_blank=True)


class Supplementary(s.Serializer):
    min_outstanding = s.IntegerField(min_value=1, max_value=20)
    max_outstanding = s.IntegerField(min_value=1, max_value=20)
    study_years = s.ListField(child=s.IntegerField(min_value=1, max_value=5), min_length=1, max_length=5)
    departments = s.ListField(child=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z"), min_length=1, max_length=30, required=False)
    first_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    last_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    authority_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z", required=False)
    decree_clause = s.CharField(max_length=500, required=False, allow_blank=True)


class Graduation(s.Serializer):
    final_study_year = s.IntegerField(min_value=1, max_value=5)
    departments = s.ListField(child=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z"), min_length=1, max_length=30, required=False)
    first_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    last_year = s.IntegerField(min_value=1900, max_value=2200, required=False)
    min_cumulative = s.IntegerField(min_value=0, max_value=100, required=False)
    max_carried = s.IntegerField(min_value=0, max_value=20, required=False)
    authority_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z", required=False)
    decree_clause = s.CharField(max_length=500, required=False, allow_blank=True)


class PolicyRules(s.Serializer):
    pass_mark = s.IntegerField(min_value=1, max_value=100)
    eligible_session_orders = s.ListField(child=s.IntegerField(min_value=1, max_value=100), min_length=1, max_length=10)
    include_missing_attempts = s.BooleanField()
    absent_handling = s.ChoiceField(choices=["exclude", "fail", "pending"], required=False)
    promotion_limit = s.IntegerField(min_value=0, max_value=20)
    promotion_overrides = PromotionRuleOverride(many=True, max_length=20, required=False)
    assistance = Assistance(many=True, max_length=20)
    supplementary = Supplementary(required=False)
    graduation = Graduation(required=False)


class Policy(s.Serializer):
    version = s.CharField(max_length=60)
    first_year = s.IntegerField(min_value=1900, max_value=2200)
    last_year = s.IntegerField(min_value=1900, max_value=2200)
    authority_ref = s.CharField(max_length=150)
    citation = s.CharField(max_length=150, required=False, allow_null=True)
    decree_text = s.CharField(max_length=4000, required=False, allow_null=True, allow_blank=True)
    effective_from = s.DateField(required=False, allow_null=True)
    effective_to = s.DateField(required=False, allow_null=True)
    departments = s.ListField(child=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z"), min_length=1, max_length=30,
                              required=False, allow_null=True)
    study_years = s.ListField(child=s.IntegerField(min_value=1, max_value=5), min_length=1, max_length=5,
                              required=False, allow_null=True)
    precedence = s.IntegerField(min_value=1, max_value=1000, required=False, default=100)
    retroactive = s.BooleanField(required=False, default=False)
    retroactivity_authority_ref = s.RegexField(r"\A[A-Za-z0-9_.:/-]{1,150}\Z", required=False, allow_null=True)
    supersedes_policy_id = s.UUIDField(required=False, allow_null=True)
    supersedes_version = s.CharField(max_length=60, required=False, allow_null=True)
    rules = PolicyRules()


_POLICY_TOP_KEYS = {
    "version", "first_year", "last_year", "authority_ref", "citation", "decree_text",
    "effective_from", "effective_to", "departments", "study_years", "precedence", "retroactive",
    "retroactivity_authority_ref", "supersedes_policy_id", "supersedes_version", "rules",
}


def validated(serializer, payload):
    parsed = serializer(data=payload)
    require(parsed.is_valid(), 422, "INVALID_INPUT")
    return parsed.validated_data


@transaction.atomic
def stage_policy(payload, *, actor=None, dry_run=False):
    if actor is not None:
        from .admin_access import allows

        require(allows(actor, "policy"), 403)
    require(isinstance(payload, dict) and set(payload) <= _POLICY_TOP_KEYS, 422, "INVALID_INPUT")
    data = validated(Policy, payload)
    rules = data["rules"]
    require(isinstance(payload.get("rules"), dict) and set(payload["rules"]) == set(rules)
            and data["first_year"] <= data["last_year"], 422)
    effective_from = data.get("effective_from")
    effective_to = data.get("effective_to")
    require((effective_from is None) == (effective_to is None), 422)
    if effective_from is not None:
        require(date(data["first_year"], 1, 1) <= effective_from <= effective_to <= date(data["last_year"] + 1, 12, 31), 422)
    if data.get("departments"):
        require(len(set(data["departments"])) == len(data["departments"]), 422)
    if data.get("study_years"):
        require(len(set(data["study_years"])) == len(data["study_years"]), 422)
    if data.get("retroactive"):
        require(data.get("retroactivity_authority_ref") and EVIDENCE.fullmatch(data["retroactivity_authority_ref"]),
                422, "RETROACTIVE_AUTHORITY_REQUIRED")
    supersedes_id = data.pop("supersedes_policy_id", None)
    supersedes_ver = data.pop("supersedes_version", None)
    if supersedes_ver:
        target = one("SELECT id,activated_at,superseded_at FROM faheem_mvp.academic_policies WHERE version=%s",
                     (supersedes_ver,))
        require(target and target["activated_at"] is not None and target["superseded_at"] is None,
                409, "POLICY_SUPERSESSION_INVALID")
        require(supersedes_id is None or str(supersedes_id) == str(target["id"]), 422, "POLICY_SUPERSESSION_INVALID")
        supersedes_id = target["id"]
    elif supersedes_id is not None:
        target = one("SELECT id,activated_at,superseded_at FROM faheem_mvp.academic_policies WHERE id=%s",
                     (str(supersedes_id),))
        require(target and target["activated_at"] is not None and target["superseded_at"] is None,
                409, "POLICY_SUPERSESSION_INVALID")
    if supersedes_id is not None:
        data["supersedes_policy_id"] = str(supersedes_id)

    orders = rules["eligible_session_orders"]
    assistance = rules["assistance"]
    require(len(set(orders)) == len(orders)
            and all(rule["courses"] <= rule["outstanding"] and rule["candidate_mark"] < rules["pass_mark"]
                    for rule in assistance), 422)
    seen_assistance = set()
    for raw, rule in zip(payload["rules"]["assistance"], assistance):
        require(set(raw) == set(rule) and ("first_year" in rule) == ("last_year" in rule), 422)
        if rule.get("scope") == "exceptional" or {"study_years", "departments", "first_year"} & rule.keys():
            require(rule.get("authority_ref"), 422, "ASSISTANCE_AUTHORITY_REQUIRED")
        if "first_year" in rule:
            require(data["first_year"] <= rule["first_year"] <= rule["last_year"] <= data["last_year"], 422)
        signature = (
            rule["outstanding"], rule["candidate_mark"], rule["courses"],
            rule.get("first_year"), rule.get("last_year"),
            tuple(sorted(rule.get("study_years") or ())),
            tuple(sorted(rule.get("departments") or ())),
            rule.get("precedence", 100),
        )
        require(signature not in seen_assistance, 422, "ASSISTANCE_RULE_CONFLICT")
        seen_assistance.add(signature)
    if override_rules := rules.get("promotion_overrides"):
        seen_overrides = set()
        for raw, item in zip(payload["rules"]["promotion_overrides"], override_rules):
            require(set(raw) == set(item) and data["first_year"] <= item["academic_year"] <= data["last_year"], 422)
            ov_sig = (item["academic_year"], tuple(sorted(item.get("study_years") or ())),
                      tuple(sorted(item.get("departments") or ())))
            require(ov_sig not in seen_overrides, 422, "PROMOTION_OVERRIDE_CONFLICT")
            seen_overrides.add(ov_sig)
    if supplementary := rules.get("supplementary"):
        require(set(payload["rules"]["supplementary"]) == set(supplementary)
                and ("first_year" in supplementary) == ("last_year" in supplementary)
                and supplementary["min_outstanding"] <= supplementary["max_outstanding"]
                and len(set(supplementary["study_years"])) == len(supplementary["study_years"]), 422)
        if "first_year" in supplementary:
            require(data["first_year"] <= supplementary["first_year"] <= supplementary["last_year"] <= data["last_year"], 422)
    if graduation := rules.get("graduation"):
        require(set(payload["rules"]["graduation"]) == set(graduation)
                and ("first_year" in graduation) == ("last_year" in graduation), 422)
        if "first_year" in graduation:
            require(data["first_year"] <= graduation["first_year"] <= graduation["last_year"] <= data["last_year"], 422)
    require(EVIDENCE.fullmatch(data["authority_ref"]), 422)

    record = {"id": str(uuid4()), **{k: v for k, v in data.items() if k != "rules"}, "rules": json_value(rules)}
    policy = insert("academic_policies", record, returning="id", ignore=True)
    if policy:
        if not dry_run:
            audit("policy_draft_staged", actor, policy, data["authority_ref"])
        else:
            preview = policy_preview(policy)
            transaction.set_rollback(True)
            return {
                "dry_run": True,
                "policy_id": policy,
                "version": data["version"],
                "authority_ref": data["authority_ref"],
                "citation": data.get("citation"),
                "has_decree_text": bool(data.get("decree_text")),
                "existing": False,
                "overlapping_active_policies": preview["overlapping_active_policies"],
                "requires_retroactivity_authority": preview["requires_retroactivity_authority"],
                "official_records": preview["official_records"],
            }
        return policy
    existing = one("SELECT * FROM faheem_mvp.academic_policies WHERE version=%s", (data["version"],))
    def _norm(val):
        return str(val) if isinstance(val, uuid4().__class__) else val
    require(existing and all(_norm(existing.get(key)) == _norm(value) for key, value in data.items()),
            409, "POLICY_DRAFT_CONFLICT")
    if dry_run:
        preview = policy_preview(existing["id"])
        transaction.set_rollback(True)
        return {
            "dry_run": True,
            "policy_id": str(existing["id"]),
            "version": data["version"],
            "authority_ref": data["authority_ref"],
            "citation": data.get("citation"),
            "has_decree_text": bool(data.get("decree_text")),
            "existing": True,
            "overlapping_active_policies": preview["overlapping_active_policies"],
            "requires_retroactivity_authority": preview["requires_retroactivity_authority"],
            "official_records": preview["official_records"],
        }
    return existing["id"]


def _policies_overlap(a, b):
    if max(a["first_year"], b["first_year"]) > min(a["last_year"], b["last_year"]):
        return False
    if a.get("effective_from") is not None and b.get("effective_from") is not None:
        if max(a["effective_from"], b["effective_from"]) > min(a["effective_to"], b["effective_to"]):
            return False
    if a.get("departments") is not None and b.get("departments") is not None:
        if not (set(a["departments"]) & set(b["departments"])):
            return False
    if a.get("study_years") is not None and b.get("study_years") is not None:
        if not (set(a["study_years"]) & set(b["study_years"])):
            return False
    return True


def _affected_policy_records(first_year, last_year, departments=None):
    return [row["academic_record_id"] for row in query("""
        SELECT DISTINCT i.academic_record_id
        FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        JOIN faheem_mvp.academic_records r ON r.id=i.academic_record_id
        WHERE y.start_year BETWEEN %s AND %s
          AND (%s::varchar[] IS NULL OR r.department_code = ANY(%s::varchar[]))
        ORDER BY i.academic_record_id
    """, (first_year, last_year, departments, departments))]


def _policy_diff(policy, prior):
    prior_rules = prior["rules"] if prior else {}
    changed_rules = sorted(key for key in policy["rules"].keys() | prior_rules.keys()
                           if policy["rules"].get(key) != prior_rules.get(key))
    rule_diffs = {key: {"before": prior_rules.get(key), "after": policy["rules"].get(key)} for key in changed_rules}
    meta_fields = ("first_year", "last_year", "effective_from", "effective_to", "departments", "study_years",
                   "precedence", "citation", "retroactive")
    metadata_diffs = {field: {"before": prior.get(field) if prior else None, "after": policy.get(field)}
                      for field in meta_fields if (prior.get(field) if prior else None) != policy.get(field)}
    return changed_rules, rule_diffs, metadata_diffs


def policy_preview(policy_id):
    policy = one("""
        SELECT id,version,first_year,last_year,authority_ref,citation,decree_text,effective_from,effective_to,
               departments,study_years,precedence,retroactive,retroactivity_authority_ref,
               supersedes_policy_id,rules,activated_at,superseded_at,superseded_by,rolled_back_at
        FROM faheem_mvp.academic_policies WHERE id=%s
    """, (policy_id,))
    require(policy, 404)
    prior = None
    if policy["supersedes_policy_id"]:
        prior = one("""
            SELECT id,version,authority_ref,first_year,last_year,effective_from,effective_to,
                   departments,study_years,precedence,citation,retroactive,rules
            FROM faheem_mvp.academic_policies WHERE id=%s
        """, (policy["supersedes_policy_id"],))
    if not prior:
        prior = one("""
            SELECT id,version,authority_ref,first_year,last_year,effective_from,effective_to,
                   departments,study_years,precedence,citation,retroactive,rules
            FROM faheem_mvp.academic_policies
            WHERE activated_at IS NOT NULL AND superseded_at IS NULL AND id<>%s AND first_year<=%s
            ORDER BY first_year DESC LIMIT 1
        """, (policy_id, policy["first_year"]))
    depts = policy["departments"]
    population = one("""
        SELECT count(DISTINCT i.academic_record_id) AS official_records,count(DISTINCT i.academic_year_id) AS roster_years
        FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_years y ON y.id=i.academic_year_id
        JOIN faheem_mvp.academic_records r ON r.id=i.academic_record_id
        WHERE y.start_year BETWEEN %s AND %s
          AND (%s::varchar[] IS NULL OR r.department_code = ANY(%s::varchar[]))
    """, (policy["first_year"], policy["last_year"], depts, depts))
    evaluated = one("""
        SELECT count(DISTINCT e.academic_record_id) AS evaluated_records
        FROM faheem_mvp.annual_academic_evaluations e
        JOIN faheem_mvp.academic_years y ON y.id=e.academic_year_id
        JOIN faheem_mvp.academic_records r ON r.id=e.academic_record_id
        WHERE y.start_year BETWEEN %s AND %s AND e.result->>'state'='evaluated'
          AND (%s::varchar[] IS NULL OR r.department_code = ANY(%s::varchar[]))
    """, (policy["first_year"], policy["last_year"], depts, depts))["evaluated_records"]
    affected_years = query("""
        SELECT id,start_year,label FROM faheem_mvp.academic_years
        WHERE start_year BETWEEN %s AND %s ORDER BY start_year
    """, (policy["first_year"], policy["last_year"]))
    active_others = query("""
        SELECT id,version,authority_ref,first_year,last_year,effective_from,effective_to,departments,study_years,precedence
        FROM faheem_mvp.academic_policies
        WHERE activated_at IS NOT NULL AND superseded_at IS NULL AND id<>%s
    """, (policy_id,))
    overlapping = [row["version"] for row in active_others if _policies_overlap(policy, row)]
    promotion_overrides = query("""
        SELECT o.id,y.start_year,o.prior_limit,o.override_limit,o.reason,o.evidence_ref,o.signer,o.created_at
        FROM faheem_mvp.promotion_limit_overrides o
        JOIN faheem_mvp.academic_years y ON y.id=o.academic_year_id
        WHERE o.policy_id=%s AND o.revoked_at IS NULL ORDER BY o.id DESC
    """, (policy_id,))
    changed_rules, rule_diffs, metadata_diffs = _policy_diff(policy, prior)
    open_year = config("open_academic_year")
    requires_retro = bool((open_year and policy["first_year"] < open_year)
                          or (prior and open_year and prior["first_year"] < open_year))
    return {
        **policy,
        **population,
        "comparison_version": prior["version"] if prior else None,
        "prior_authority_ref": prior["authority_ref"] if prior else None,
        "changed_rules": changed_rules,
        "rule_diffs": rule_diffs,
        "metadata_diffs": metadata_diffs,
        "affected_years": affected_years,
        "evaluated_records_in_scope": evaluated,
        "requires_retroactivity_authority": requires_retro,
        "overlapping_active_policies": overlapping,
        "promotion_overrides": promotion_overrides,
    }


@transaction.atomic
def activate_policy(policy_id, actor, authority, *, retroactive_authority=None):
    from .admin_access import allows

    require(config("policy_activation"), 503)
    require(allows(actor, "policy"), 403)
    execute("LOCK TABLE faheem_mvp.academic_policies IN SHARE ROW EXCLUSIVE MODE")
    policy = one("SELECT * FROM faheem_mvp.academic_policies WHERE id=%s FOR UPDATE", (policy_id,))
    require(policy and hmac.compare_digest(policy["authority_ref"].encode(), authority.encode()), 422)
    require(not policy["superseded_at"] and not policy["rolled_back_at"], 409, "POLICY_ALREADY_SUPERSEDED")
    if policy["activated_at"]:
        return

    start = config("open_academic_year")
    require(start and policy["first_year"] <= start + 1, 422, "POLICY_OUT_OF_WINDOW")

    active_others = query("""
        SELECT * FROM faheem_mvp.academic_policies
        WHERE activated_at IS NOT NULL AND superseded_at IS NULL AND id<>%s
        ORDER BY first_year, id FOR UPDATE
    """, (policy_id,))
    overlapping = [other for other in active_others if _policies_overlap(policy, other)]

    prior = None
    if policy["supersedes_policy_id"]:
        prior = one("SELECT * FROM faheem_mvp.academic_policies WHERE id=%s FOR UPDATE",
                    (policy["supersedes_policy_id"],))
        require(prior and prior["activated_at"] is not None and prior["superseded_at"] is None,
                409, "POLICY_SUPERSESSION_INVALID")
        require(all(other["id"] == prior["id"] for other in overlapping), 409, "POLICY_PERIOD_CONFLICT")
    elif overlapping:
        require(False, 409, "POLICY_PERIOD_CONFLICT")

    historical = policy["first_year"] < start or (prior is not None and prior["first_year"] < start)
    if historical:
        require(policy["retroactive"], 422, "POLICY_OUT_OF_WINDOW")
    if historical or policy["retroactive"]:
        ref = policy["retroactivity_authority_ref"]
        require(ref and retroactive_authority and hmac.compare_digest(ref.encode(), retroactive_authority.encode()),
                422, "RETROACTIVE_AUTHORITY_REQUIRED")

    min_year = min(policy["first_year"], prior["first_year"]) if prior else policy["first_year"]
    max_year = max(policy["last_year"], prior["last_year"]) if prior else policy["last_year"]
    depts = None if (policy["departments"] is None or (prior and prior["departments"] is None)) else sorted(
        set(policy["departments"] or ()) | set((prior and prior["departments"]) or ())
    )
    records = _affected_policy_records(min_year, max_year, depts)
    _, rule_diffs, _ = _policy_diff(policy, prior)

    if prior:
        execute("""
            UPDATE faheem_mvp.academic_policies
            SET superseded_at=now(),superseded_by=%s,supersession_actor=%s,
                supersession_authority_ref=%s,supersession_reason='SUPERSEDED'
            WHERE id=%s
        """, (policy_id, actor, authority, prior["id"]))

    execute("UPDATE faheem_mvp.academic_policies SET activated_at=now(),activation_actor=%s WHERE id=%s",
            (actor, policy_id))

    insert("academic_policy_events", {
        "policy_id": policy_id,
        "related_policy_id": prior["id"] if prior else None,
        "event_type": "superseded" if prior else "activated",
        "actor": actor,
        "authority_ref": authority,
        "prior_authority_ref": prior["authority_ref"] if prior else None,
        "retroactivity_authority_ref": retroactive_authority,
        "reason": "SUPERSEDED" if prior else "ACTIVATED",
        "affected_records": len(records),
        "diff": json_value(rule_diffs),
    })
    if prior:
        audit("policy_superseded", actor, f"{prior['id']}:{policy_id}", authority)
    audit("policy_activated", actor, policy_id, authority)
    invalidate_records(records)
    for index in range(0, len(records), 100):
        emit("AcademicPolicyActivated", f"policy:{policy_id}:{index // 100}", {"record_ids": records[index:index + 100]})


@transaction.atomic
def rollback_policy(policy_id, actor, authority, reason, *, retroactive_authority=None):
    from .admin_access import allows

    require(config("policy_activation"), 503)
    require(allows(actor, "policy"), 403)
    require(EVIDENCE.fullmatch(authority) and re.fullmatch(r"[A-Z0-9_]{3,60}", reason), 422)
    execute("LOCK TABLE faheem_mvp.academic_policies IN SHARE ROW EXCLUSIVE MODE")
    policy = one("SELECT * FROM faheem_mvp.academic_policies WHERE id=%s FOR UPDATE", (policy_id,))
    require(policy and policy["activated_at"] is not None and policy["superseded_at"] is None,
            409, "POLICY_NOT_ACTIVE")

    start = config("open_academic_year")
    if policy["first_year"] < start:
        require(retroactive_authority and EVIDENCE.fullmatch(retroactive_authority),
                409, "RETROACTIVE_AUTHORITY_REQUIRED")

    restored = None
    if policy["supersedes_policy_id"]:
        prior = one("SELECT * FROM faheem_mvp.academic_policies WHERE id=%s FOR UPDATE",
                    (policy["supersedes_policy_id"],))
        if prior and prior["superseded_by"] == policy["id"] and prior["rolled_back_at"] is None:
            restored = prior

    execute("""
        UPDATE faheem_mvp.academic_policies
        SET superseded_at=now(),rolled_back_at=now(),supersession_actor=%s,
            supersession_authority_ref=%s,supersession_reason=%s
        WHERE id=%s
    """, (actor, authority, reason, policy_id))

    if restored:
        execute("""
            UPDATE faheem_mvp.academic_policies
            SET superseded_at=NULL,superseded_by=NULL
            WHERE id=%s
        """, (restored["id"],))

    min_year = min(policy["first_year"], restored["first_year"]) if restored else policy["first_year"]
    max_year = max(policy["last_year"], restored["last_year"]) if restored else policy["last_year"]
    depts = None if (policy["departments"] is None or (restored and restored["departments"] is None)) else sorted(
        set(policy["departments"] or ()) | set((restored and restored["departments"]) or ())
    )
    records = _affected_policy_records(min_year, max_year, depts)
    event_id = insert("academic_policy_events", {
        "policy_id": policy_id,
        "related_policy_id": restored["id"] if restored else None,
        "event_type": "rolled_back",
        "actor": actor,
        "authority_ref": authority,
        "prior_authority_ref": policy["authority_ref"],
        "retroactivity_authority_ref": retroactive_authority,
        "reason": reason,
        "affected_records": len(records),
        "diff": json_value({}),
    }, returning="id")
    audit("policy_rolled_back", actor, policy_id, authority)
    invalidate_records(records)
    for index in range(0, len(records), 100):
        emit("AcademicPolicyRolledBack", f"policy-rollback:{policy_id}:{event_id}:{index // 100}",
             {"record_ids": records[index:index + 100]})
    return restored["id"] if restored else None


def _affected_override_records(year_id, departments=None):
    return [row["academic_record_id"] for row in query("""
        SELECT DISTINCT target.academic_record_id FROM (
            SELECT academic_record_id FROM faheem_mvp.yearly_exam_identities WHERE academic_year_id=%s
            UNION
            SELECT academic_record_id FROM faheem_mvp.year_end_inputs WHERE academic_year_id=%s
            UNION
            SELECT g.academic_record_id FROM faheem_mvp.current_grades g
            JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id WHERE s.academic_year_id=%s
        ) AS target
        JOIN faheem_mvp.academic_records r ON r.id=target.academic_record_id
        WHERE r.provenance='faculty' AND r.replaced_by IS NULL
          AND (%s::varchar[] IS NULL OR r.department_code = ANY(%s::varchar[]))
        ORDER BY target.academic_record_id
    """, (year_id, year_id, year_id, departments, departments))]


@transaction.atomic
def set_promotion_override(actor, year, limit, reason, evidence, *,
                           study_years=None, departments=None, retroactive_authority=None):
    from .admin_access import allows

    require(allows(actor, "policy"), 403)
    require(config("policy_activation"), 503)
    require(isinstance(limit, int) and not isinstance(limit, bool) and 0 <= limit <= 20, 422)
    require(EVIDENCE.fullmatch(evidence) and re.fullmatch(r"[A-Z0-9_]{3,60}", reason), 422)
    if study_years is not None:
        require(study_years and len(set(study_years)) == len(study_years)
                and all(1 <= val <= 5 for val in study_years), 422)
    if departments is not None:
        require(departments and len(set(departments)) == len(departments)
                and all(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", code) for code in departments), 422)

    if 1900 <= year <= 2200:
        year_row = one("SELECT id,start_year,label FROM faheem_mvp.academic_years WHERE start_year=%s FOR UPDATE", (year,))
    else:
        year_row = one("SELECT id,start_year,label FROM faheem_mvp.academic_years WHERE id=%s FOR UPDATE", (year,))
    require(year_row, 404, "ACADEMIC_YEAR_NOT_FOUND")

    start_year = year_row["start_year"]
    open_year = config("open_academic_year")
    is_retroactive = bool(open_year and start_year < open_year)
    if is_retroactive:
        require(retroactive_authority and EVIDENCE.fullmatch(retroactive_authority),
                409, "RETROACTIVE_AUTHORITY_REQUIRED")

    execute("LOCK TABLE faheem_mvp.academic_policies IN SHARE MODE")
    policies = query("""
        SELECT id,version,rules,departments,study_years,precedence
        FROM faheem_mvp.academic_policies
        WHERE activated_at IS NOT NULL AND superseded_at IS NULL AND %s BETWEEN first_year AND last_year
        ORDER BY precedence DESC, id
    """, (start_year,))
    matching_policies = [
        p for p in policies
        if (departments is None or p["departments"] is None or set(departments) <= set(p["departments"]))
        and (study_years is None or p["study_years"] is None or set(study_years) <= set(p["study_years"]))
    ]
    require(matching_policies, 409, "POLICY_UNAVAILABLE")
    top_prec = matching_policies[0]["precedence"]
    top_policies = [p for p in matching_policies if p["precedence"] == top_prec]
    require(len(top_policies) == 1, 409, "POLICY_PERIOD_CONFLICT")
    policy = top_policies[0]

    existing = query("""
        SELECT id,override_limit,study_years,departments FROM faheem_mvp.promotion_limit_overrides
        WHERE academic_year_id=%s AND revoked_at IS NULL ORDER BY id DESC FOR UPDATE
    """, (year_row["id"],))
    norm_sy = sorted(study_years) if study_years else None
    norm_depts = sorted(departments) if departments else None
    exact = [row for row in existing if row["study_years"] == norm_sy and row["departments"] == norm_depts]
    if exact and exact[0]["override_limit"] == limit:
        return exact[0]["id"]
    prior_limit = exact[0]["override_limit"] if exact else policy["rules"]["promotion_limit"]
    require(prior_limit != limit, 422, "PROMOTION_OVERRIDE_NO_CHANGE")

    for row in exact:
        execute("""
            UPDATE faheem_mvp.promotion_limit_overrides
            SET revoked_at=now(),revoked_by=%s,revoked_evidence_ref=%s,revoked_reason='SUPERSEDED_BY_OVERRIDE'
            WHERE id=%s
        """, (actor, evidence, row["id"]))

    entry = insert("promotion_limit_overrides", {
        "academic_year_id": year_row["id"],
        "policy_id": policy["id"],
        "prior_limit": prior_limit,
        "override_limit": limit,
        "study_years": norm_sy,
        "departments": norm_depts,
        "signer": actor,
        "reason": reason,
        "evidence_ref": evidence,
        "retroactive": is_retroactive,
        "retroactivity_authority_ref": retroactive_authority if is_retroactive else None,
    }, returning="id")

    affected = _affected_override_records(year_row["id"], norm_depts)
    invalidate_records(affected)
    for index in range(0, len(affected), 100):
        emit("PromotionLimitOverrideChanged", f"promotion-override:{entry}:{index // 100}",
             {"record_ids": affected[index:index + 100]})
    audit("promotion_limit_override_changed", actor, f"{year_row['id']}:{entry}", evidence)
    return entry


@transaction.atomic
def revoke_promotion_override(actor, override_id, reason, evidence, *, retroactive_authority=None):
    from .admin_access import allows

    require(allows(actor, "policy"), 403)
    require(config("policy_activation"), 503)
    require(EVIDENCE.fullmatch(evidence) and re.fullmatch(r"[A-Z0-9_]{3,60}", reason), 422)
    row = one("""
        SELECT o.*, y.start_year FROM faheem_mvp.promotion_limit_overrides o
        JOIN faheem_mvp.academic_years y ON y.id=o.academic_year_id
        WHERE o.id=%s FOR UPDATE OF o
    """, (override_id,))
    require(row and row["revoked_at"] is None, 404, "PROMOTION_OVERRIDE_NOT_FOUND")
    open_year = config("open_academic_year")
    if open_year and row["start_year"] < open_year:
        require(retroactive_authority and EVIDENCE.fullmatch(retroactive_authority),
                409, "RETROACTIVE_AUTHORITY_REQUIRED")
    execute("""
        UPDATE faheem_mvp.promotion_limit_overrides
        SET revoked_at=now(),revoked_by=%s,revoked_evidence_ref=%s,revoked_reason=%s
        WHERE id=%s
    """, (actor, evidence, reason, override_id))
    affected = _affected_override_records(row["academic_year_id"], row["departments"])
    invalidate_records(affected)
    for index in range(0, len(affected), 100):
        emit("PromotionLimitOverrideChanged", f"promotion-override-revoked:{override_id}:{index // 100}",
             {"record_ids": affected[index:index + 100]})
    audit("promotion_limit_override_revoked", actor, override_id, evidence)


def promotion_overrides(actor, year=None, after=0, limit=16):
    from .admin_access import allows

    require(allows(actor, "policy"), 403)
    return query("""
        SELECT o.id,y.start_year,p.version AS policy_version,o.prior_limit,o.override_limit,
               o.study_years,o.departments,o.signer,o.reason,o.evidence_ref,o.retroactive,
               o.revoked_at,o.revoked_reason,o.created_at
        FROM faheem_mvp.promotion_limit_overrides o
        JOIN faheem_mvp.academic_years y ON y.id=o.academic_year_id
        JOIN faheem_mvp.academic_policies p ON p.id=o.policy_id
        WHERE o.id>%s AND (%s::int IS NULL OR y.start_year=%s OR y.id=%s)
        ORDER BY o.id LIMIT %s
    """, (after, year, year, year, limit))


def carried_overrides(actor, record=None, after=0, limit=16):
    from .admin_access import allows

    require(allows(actor, "policy"), 403)
    return query("""
        SELECT c.id,c.academic_record_id,c.academic_year_id,c.course_id,c.policy_id,
               c.was_carried,c.is_carried,c.signer,c.reason,c.evidence_ref,c.created_at
        FROM faheem_mvp.carried_course_overrides c
        WHERE c.id>%s AND (%s::bigint IS NULL OR c.academic_record_id=%s)
        ORDER BY c.id LIMIT %s
    """, (after, record, record, limit))


def verify_worked_cases(payload):
    """Evaluate signed faculty worked cases against a staged/active or inline policy payload under U12."""
    require(isinstance(payload, dict) and isinstance(payload.get("cases"), list)
            and 1 <= len(payload["cases"]) <= 100, 422, "INVALID_INPUT")
    if payload.get("policy") is not None:
        raw_policy = payload["policy"]
        require(isinstance(raw_policy, dict) and set(raw_policy) <= _POLICY_TOP_KEYS, 422, "INVALID_INPUT")
        policy_data = validated(Policy, raw_policy)
        require(isinstance(raw_policy.get("rules"), dict)
                and set(raw_policy["rules"]) == set(policy_data["rules"])
                and policy_data["first_year"] <= policy_data["last_year"], 422, "INVALID_INPUT")
        rules = policy_data["rules"]
        orders = rules["eligible_session_orders"]
        require(len(set(orders)) == len(orders)
                and all(rule["courses"] <= rule["outstanding"] and rule["candidate_mark"] < rules["pass_mark"]
                        for rule in rules["assistance"]), 422, "INVALID_INPUT")
        for raw_rule, rule in zip(raw_policy["rules"]["assistance"], rules["assistance"]):
            require(set(raw_rule) == set(rule) and ("first_year" in rule) == ("last_year" in rule), 422, "INVALID_INPUT")
            if rule.get("scope") == "exceptional" or {"study_years", "departments", "first_year"} & rule.keys():
                require(rule.get("authority_ref"), 422, "ASSISTANCE_AUTHORITY_REQUIRED")
        meta = {
            "version": policy_data["version"],
            "authority_ref": policy_data["authority_ref"],
            "citation": policy_data.get("citation"),
            "decree_text": policy_data.get("decree_text"),
            "first_year": policy_data["first_year"],
            "last_year": policy_data["last_year"],
            "departments": policy_data.get("departments"),
            "study_years": policy_data.get("study_years"),
        }
    else:
        version = payload.get("policy_version")
        require(isinstance(version, str) and version.strip(), 422, "INVALID_INPUT")
        stored = one("""
            SELECT version,authority_ref,citation,decree_text,first_year,last_year,departments,study_years,rules
            FROM faheem_mvp.academic_policies WHERE version=%s
        """, (version.strip(),))
        require(stored, 404, "POLICY_UNAVAILABLE")
        rules = stored["rules"]
        meta = {key: stored[key] for key in (
            "version", "authority_ref", "citation", "decree_text",
            "first_year", "last_year", "departments", "study_years",
        )}

    rules_with_meta = {
        **rules,
        "_policy_version": meta["version"],
        "_policy_authority_ref": meta.get("citation") or meta["authority_ref"],
        "_policy_decree_text": meta.get("decree_text"),
        "_promotion_limit_default": rules["promotion_limit"],
    }
    seen_ids = set()
    results = []
    for item in payload["cases"]:
        require(isinstance(item, dict), 422, "INVALID_INPUT")
        cid = item.get("case_id")
        require(isinstance(cid, str) and 1 <= len(cid.strip()) <= 64 and cid not in seen_ids, 422, "INVALID_INPUT")
        seen_ids.add(cid)
        department = item.get("department")
        study_year = item.get("study_year")
        start_year = item.get("academic_start_year")
        require(type(start_year) is int and 1900 <= start_year <= 2200, 422, "INVALID_INPUT")
        require(study_year is None or (type(study_year) is int and 1 <= study_year <= 5), 422, "INVALID_INPUT")
        require(isinstance(item.get("curriculum"), list) and all(type(c) is int for c in item["curriculum"]),
                422, "INVALID_INPUT")
        require(isinstance(item.get("attempts"), list) and all(isinstance(a, dict) for a in item["attempts"]),
                422, "INVALID_INPUT")
        expected = item.get("expected")
        require(isinstance(expected, dict) and expected, 422, "INVALID_INPUT")

        in_top_scope = (
            meta["first_year"] <= start_year <= meta["last_year"]
            and (meta.get("departments") is None or department in meta["departments"])
            and (meta.get("study_years") is None or study_year in meta["study_years"])
        )
        attempts = [
            {
                "academic_year_id": a.get("academic_year_id", a.get("start_year", start_year)),
                **a,
            }
            for a in item["attempts"]
        ]
        if in_top_scope:
            period_rules = None
        else:
            period_rules = {a["academic_year_id"]: None for a in attempts}
        actual = calculate(
            attempts,
            rules_with_meta,
            item["curriculum"],
            bool(item.get("complete", True)),
            period_rules=period_rules,
            overrides=item.get("overrides"),
            study_year=study_year,
            previous_assistance=item.get("previous_assistance"),
            department=department,
            academic_start_year=start_year,
            completeness=item.get("completeness"),
        )
        mismatches = {}
        for field, want in expected.items():
            got = actual.get(field)
            if field == "annual" and isinstance(want, dict) and isinstance(got, dict):
                norm_want = {int(k): v for k, v in want.items()}
                diff = {yr: {"expected": val, "actual": got.get(yr)}
                        for yr, val in norm_want.items() if got.get(yr) != val}
                if diff:
                    mismatches["annual"] = diff
            elif got != want:
                mismatches[field] = {"expected": want, "actual": got}
        results.append({
            "case_id": cid,
            "matched": not mismatches,
            "department": department,
            "study_year": study_year,
            "academic_start_year": start_year,
            "mismatches": mismatches,
            "actual": {
                "state": actual["state"],
                "readiness_state": actual["readiness_state"],
                "blocking_reason": actual["blocking_reason"],
                "academic_outcome": actual["academic_outcome"],
                "promotion": actual["promotion"],
                "assistance_status": actual["assistance_status"],
                "assistance_authority": actual["assistance_authority"],
                "carry_status": actual["carry_status"],
                "carried_courses": actual["carried_courses"],
                "annual": actual["annual"],
                "cumulative": actual["cumulative"],
                "promotion_limit_used": actual["promotion_limit_used"],
                "supplementary_eligible": actual["supplementary_eligible"],
                "graduation_eligible": actual["graduation_eligible"],
            },
        })
    return {
        "matched": all(r["matched"] for r in results),
        "policy_version": meta["version"],
        "authority_ref": meta["authority_ref"],
        "citation": meta.get("citation"),
        "has_decree_text": bool(meta.get("decree_text")),
        "cases_total": len(results),
        "cases_passed": sum(1 for r in results if r["matched"]),
        "results": results,
    }
