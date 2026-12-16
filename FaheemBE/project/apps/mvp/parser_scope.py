import re

from django.db import transaction
from django.utils.timezone import now

from .support import arabic_key, digest, encoded, insert, json_value, one, require


def profile_digest(schema):
    return digest(encoded(schema))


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
    if "layouts" not in schema:
        return {None: scope_context(scope, schema)}
    layouts = schema["layouts"]
    study_year = schema.get("study_year")
    require(set(schema) <= {"layouts", "study_year"} and isinstance(layouts, dict) and 1 <= len(layouts) <= 8
            and (study_year is None or type(study_year) is int)
            and all(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) for key in layouts),
            422, "PARSER_LAYOUTS_INVALID")
    return {key: scope_context(scope, layout, expected_study_year=study_year) for key, layout in layouts.items()}


@transaction.atomic
def register_profile(payload):
    from .identity import EVIDENCE, audit

    require(isinstance(payload, dict), 422, "INVALID_INPUT")
    profile, scope, evidence = (payload.get(key) for key in ("profile_id", "scope_id", "evidence_ref"))
    schema = payload.get("schema")
    require(isinstance(profile, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile)
            and type(scope) is int and scope > 0 and isinstance(evidence, str)
            and EVIDENCE.fullmatch(evidence), 422, "INVALID_INPUT")
    _profile_contexts(scope, schema)
    insert("parser_profiles", {"id": profile, "schema": json_value(schema),
           "evidence_ref": evidence, "approved_at": now()}, ignore=True)
    stored = one("SELECT schema FROM faheem_mvp.parser_profiles WHERE id=%s FOR UPDATE", (profile,))
    require(stored["schema"] == schema, 409, "PARSER_PROFILE_IMMUTABLE")
    if insert("parser_profile_scopes", {"profile_id": profile, "scope_id": scope,
              "profile_digest": profile_digest(stored["schema"]), "evidence_ref": evidence}, ignore=True):
        audit("parser_scope_approved", None, f"{profile}/{scope}", evidence)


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
