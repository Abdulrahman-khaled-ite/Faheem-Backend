import re

from django.db import transaction
from django.utils.timezone import now

from .support import arabic_key, digest, encoded, insert, json_value, one, require


def profile_digest(schema):
    return digest(encoded(schema))


_RECT_ERROR = "PARSER_GEOMETRY_INVALID"


def _valid_rect(values):
    require(isinstance(values, list) and len(values) == 4
            and all(type(v) in (int, float) for v in values)
            and values[0] < values[2] and values[1] < values[3], 422, _RECT_ERROR)
    return values


def _validate_layout_rules(schema):
    require(not schema.get("ocr") and not schema.get("multi_scope"), 422, "UNSUPPORTED_CORPUS_MODE")
    fields = schema.get("context", {})
    for field in fields.values():
        if "rect" in field:
            _valid_rect(field["rect"])
    if "absence_labels" in schema:
        labels = schema["absence_labels"]
        require(isinstance(labels, list) and len(labels) <= 20
                and all(isinstance(v, str) and 1 <= len(v) <= 40 for v in labels), 422, "PARSER_ABSENCE_LABELS_INVALID")
    if "headers" in schema:
        headers = schema["headers"]
        require(isinstance(headers, dict) and set(headers) <= {"exam_number", "name", "final"}
                and all(isinstance(v, str) and len(v) <= 80 for v in headers.values()), 422, "PARSER_HEADERS_INVALID")
    if "allowed_components" in schema:
        allowed = schema["allowed_components"]
        require(isinstance(allowed, list) and len(allowed) <= 20
                and all(isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", k) for k in allowed),
                422, "PARSER_COMPONENTS_INVALID")
    if "official_effect_components" in schema:
        official = schema["official_effect_components"]
        require(isinstance(official, list) and len(official) <= 20
                and len(set(official)) == len(official)
                and all(isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", k) for k in official),
                422, "PARSER_COMPONENTS_INVALID")
        if "allowed_components" in schema:
            require(set(official) <= set(schema["allowed_components"]), 422, "PARSER_COMPONENT_NOT_ALLOWED")
    geometry_keys = {"body", "columns", "row_height"}
    if geometry_keys & set(schema):
        require(geometry_keys <= set(schema), 422, _RECT_ERROR)
        body = _valid_rect(schema["body"])
        columns = schema["columns"]
        required = {"exam_number", "name", "final"}
        require(isinstance(columns, dict) and required <= set(columns) and len(columns) <= 23, 422, _RECT_ERROR)
        allowed_set = set(schema["allowed_components"]) if "allowed_components" in schema else None
        intervals = []
        for name, bounds in columns.items():
            require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name), 422, "PARSER_COMPONENTS_INVALID")
            if name not in required and allowed_set is not None:
                require(name in allowed_set, 422, "PARSER_COMPONENT_NOT_ALLOWED")
            require(isinstance(bounds, list) and len(bounds) == 2
                    and all(type(v) in (int, float) for v in bounds)
                    and body[0] <= bounds[0] < bounds[1] <= body[2], 422, _RECT_ERROR)
            intervals.append((bounds[0], bounds[1]))
        intervals.sort()
        require(all(cur[1] <= nxt[0] for cur, nxt in zip(intervals, intervals[1:])), 422, _RECT_ERROR)
        height = schema["row_height"]
        require(type(height) in (int, float) and height >= 6, 422, _RECT_ERROR)
        body_height = body[3] - body[1]
        row_count = round(body_height / height)
        require(1 <= row_count <= 250 and abs(body_height - row_count * height) <= 0.1, 422, _RECT_ERROR)
        final_rect = fields["final_column"].get("rect")
        if final_rect is not None:
            left, right = columns["final"]
            require(max(final_rect[0], left) < min(final_rect[2], right), 422, _RECT_ERROR)


def scope_context(scope_id, schema, *, expected_study_year=None):
    scope = one("""
        SELECT s.course_id,c.name,c.code,c.original_study_year_id,y.label AS calendar_year,e.label AS session
        FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.courses c ON c.id=s.course_id
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id WHERE s.id=%s
    """, (scope_id,))
    require(scope and isinstance(schema, dict), 422, "PARSER_SCOPE_INVALID")
    study_year = schema.get("study_year", expected_study_year)
    if study_year is not None:
        require(type(study_year) is int and study_year == scope["original_study_year_id"], 422, "PARSER_STUDY_YEAR_MISMATCH")
    fields = schema.get("context")
    require(isinstance(fields, dict) and set(fields) == {"course", "calendar_year", "session", "final_column"}
            and all(isinstance(field, dict) and isinstance(field.get("text"), str) and arabic_key(field["text"])
                    for field in fields.values()), 422, "PARSER_CONTEXT_INCOMPLETE")
    _validate_layout_rules(schema)
    context = {key: arabic_key(field["text"]) for key, field in fields.items()}
    course = context["course"]
    alias = one("""
        SELECT min(course_id) AS id FROM faheem_mvp.course_aliases WHERE normalized_alias=%s
        HAVING count(DISTINCT course_id)=1
    """, (course,))
    require(course in {arabic_key(scope["name"]), arabic_key(scope["code"])}
            or (alias and alias["id"] == scope["course_id"]), 422, "PARSER_COURSE_MISMATCH")
    year_key = lambda value: re.sub(r"\s*[-–—/]\s*", "-", value)
    require(year_key(context["calendar_year"]) == year_key(arabic_key(scope["calendar_year"]))
            and context["session"] == arabic_key(scope["session"]), 422, "PARSER_PERIOD_MISMATCH")
    return context


def _profile_contexts(scope, schema):
    require(isinstance(schema, dict), 422, "PARSER_SCOPE_INVALID")
    require(not schema.get("ocr") and not schema.get("multi_scope"), 422, "UNSUPPORTED_CORPUS_MODE")
    if "layouts" not in schema:
        return {None: scope_context(scope, schema)}
    layouts = schema["layouts"]
    study_year = schema.get("study_year")
    official = schema.get("official_effect_components")
    require(set(schema) <= {"layouts", "study_year", "official_effect_components"} and isinstance(layouts, dict)
            and 1 <= len(layouts) <= 8
            and (study_year is None or type(study_year) is int)
            and (official is None or (
                isinstance(official, list) and len(official) <= 20 and len(set(official)) == len(official)
                and all(isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", k) for k in official)
            ))
            and all(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) for key in layouts),
            422, "PARSER_LAYOUTS_INVALID")
    return {key: scope_context(scope, layout, expected_study_year=study_year) for key, layout in layouts.items()}


@transaction.atomic
def register_profile(payload, *, dry_run=False):
    from .identity import EVIDENCE, audit

    require(isinstance(payload, dict), 422, "INVALID_INPUT")
    profile, scope, evidence = (payload.get(key) for key in ("profile_id", "scope_id", "evidence_ref"))
    schema = payload.get("schema")
    require(isinstance(profile, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile)
            and type(scope) is int and scope > 0 and isinstance(evidence, str)
            and EVIDENCE.fullmatch(evidence), 422, "INVALID_INPUT")
    contexts = _profile_contexts(scope, schema)
    existing = one("SELECT schema FROM faheem_mvp.parser_profiles WHERE id=%s FOR UPDATE", (profile,))
    if existing:
        require(existing["schema"] == schema, 409, "PARSER_PROFILE_IMMUTABLE")
    else:
        insert("parser_profiles", {"id": profile, "schema": json_value(schema),
               "evidence_ref": evidence, "approved_at": now()}, ignore=True)
    stored = one("SELECT schema FROM faheem_mvp.parser_profiles WHERE id=%s FOR UPDATE", (profile,))
    require(stored["schema"] == schema, 409, "PARSER_PROFILE_IMMUTABLE")
    bound_now = bool(insert("parser_profile_scopes", {"profile_id": profile, "scope_id": scope,
                            "profile_digest": profile_digest(stored["schema"]), "evidence_ref": evidence}, ignore=True))
    if bound_now:
        audit("parser_scope_approved", None, f"{profile}/{scope}", evidence)
    if dry_run:
        transaction.set_rollback(True)
    return {"dry_run": dry_run, "profile_id": profile, "scope_id": scope,
            "layouts": len(contexts), "bound_now": bound_now}


def approved_profile(job):
    row = one("""
        SELECT p.schema,b.profile_digest FROM faheem_mvp.parser_profile_scopes b
        JOIN faheem_mvp.parser_profiles p ON p.id=b.profile_id
        JOIN faheem_mvp.source_revisions r ON r.id=%s
        JOIN faheem_mvp.drive_files f ON f.id=r.file_id
        JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id
        JOIN faheem_mvp.publication_scopes s ON s.id=b.scope_id
        WHERE b.profile_id=%s AND b.scope_id=%s AND f.scope_id=s.id AND root.scope_id=s.id
          AND root.parser_profile_id=b.profile_id AND root.academic_year_id=s.academic_year_id AND root.active
    """, (job["revision_id"], job["parser_profile_id"], job["scope_id"]))
    require(row and row["profile_digest"] == profile_digest(row["schema"]), 422, "PARSER_PROFILE_UNAPPROVED")
    return row["schema"], _profile_contexts(job["scope_id"], row["schema"])


def approved_official_components(schema=None, layout_id=None):
    """Return the normalized set of component keys allowed official effect under U11, or None if unconstrained."""
    from .support import config

    global_raw = [k.strip().lower() for k in (config("official_effect_components") or []) if isinstance(k, str) and k.strip()]
    global_set = set(global_raw) if global_raw else None
    profile_list = None
    if isinstance(schema, dict):
        if layout_id and isinstance(schema.get("layouts"), dict) and isinstance(schema["layouts"].get(layout_id), dict):
            profile_list = schema["layouts"][layout_id].get("official_effect_components")
        if profile_list is None:
            profile_list = schema.get("official_effect_components")
    profile_set = (
        {k.strip().lower() for k in profile_list if isinstance(k, str) and k.strip()}
        if isinstance(profile_list, list) and profile_list
        else None
    )
    if global_set is not None and profile_set is not None:
        return global_set & profile_set
    return global_set if global_set is not None else profile_set


def verified_context(job, manifest):
    _, contexts = approved_profile(job)
    layout = manifest.get("layout_id")
    if layout is not None and not isinstance(layout, str):
        return False
    expected = contexts.get(layout)
    pages = manifest.get("page_context")
    return (expected is not None and manifest.get("context_verified") is True and isinstance(pages, list) and 1 <= len(pages) <= 150
            and all(isinstance(page, dict) and set(page) == set(expected)
                    and all(isinstance(value, str) and len(value) <= 500 and arabic_key(value) == expected[key]
                            for key, value in page.items())
                    for page in pages))
