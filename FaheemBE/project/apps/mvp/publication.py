import hmac
import re
from collections import Counter, defaultdict
from datetime import timedelta
from uuid import uuid4

import httpx
from django.db import transaction
from django.utils.timezone import now
from google.auth.exceptions import GoogleAuthError

from .drive import GoogleDrive
from .parser_scope import approved_official_components, approved_profile, verified_context
from .support import (
    Rejected, arabic_key, config, digest, encoded, execute, insert, json_value, one, query, require,
)


def emit(event_type, key, payload, available_at=None):
    insert("outbox_events", {
        "id": uuid4(), "type": event_type, "effect_key": key, "payload": json_value(payload),
        "available_at": available_at or now(),
    }, ignore=True)


def invalidate(record_id):
    invalidate_records([record_id])


def invalidate_records(record_ids):
    # Concurrent publications lock shared academic projections in the same order.
    records = sorted(set(record_ids))
    if not records:
        return
    execute("""
        INSERT INTO faheem_mvp.derived_academic_states (academic_record_id, input_revision)
        SELECT id,1 FROM unnest(%s::bigint[]) AS affected(id) ORDER BY id
        ON CONFLICT (academic_record_id) DO UPDATE
        SET input_revision = derived_academic_states.input_revision + 1,
            invalidated_at=CASE WHEN derived_academic_states.computed_revision=derived_academic_states.input_revision
                               THEN now() ELSE derived_academic_states.invalidated_at END,
            result=derived_academic_states.result-'effective_courses'-'effective_course_details'-'actual_pass_periods'-'attempts_history'
    """, (records,))
    execute("""
        UPDATE faheem_mvp.annual_academic_evaluations
        SET result=result-'effective_courses'-'effective_course_details'-'actual_pass_periods'-'attempts_history'
        WHERE academic_record_id=ANY(%s::bigint[])
          AND result ?| array['effective_courses','effective_course_details','actual_pass_periods','attempts_history']
    """, (records,))


def source_priority(scope_id, *, include_rejected=False):
    preferred = one("""
        SELECT o.*, f.provider_id, f.availability, f.root_id, root.parser_profile_id
        FROM faheem_mvp.drive_files f JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id
        JOIN faheem_mvp.publication_scopes s ON s.id=f.scope_id
        JOIN faheem_mvp.source_metadata_observations o ON o.file_id=f.id
        WHERE f.scope_id=%s AND root.active AND f.availability IN ('available', 'unavailable')
          AND o.provider_version = (SELECT max(latest.provider_version)
             FROM faheem_mvp.source_metadata_observations latest WHERE latest.file_id=f.id)
          AND (%s OR s.version > 0 OR NOT EXISTS (SELECT 1 FROM faheem_mvp.processing_jobs j
             WHERE j.observation_id=o.id AND j.reason='DOCUMENT_CONTEXT_INVALID'))
        ORDER BY o.modified_at DESC, o.created_at DESC, o.discovery_order DESC NULLS FIRST, f.provider_id
        LIMIT 1
    """, (scope_id, include_rejected))
    if preferred is None:
        return None
    last = one("""
        SELECT o.id,o.file_id,o.modified_at,o.created_at,o.discovery_order
        FROM faheem_mvp.publication_scopes s JOIN faheem_mvp.source_metadata_observations o
        ON o.id=s.accepted_observation_id WHERE s.id=%s
    """, (scope_id,))
    if last and preferred["id"] != last["id"]:
        if _priority(preferred) < _priority(last) or (
            _priority(preferred) == _priority(last) and preferred["file_id"] != last["file_id"]
        ):
            return None
    return preferred


def _priority(row):
    return row["modified_at"], row["created_at"], row["discovery_order"] or 0


def _canonical_components(raw, official_components=None):
    """Validate, deterministically sort, and optionally filter extracted component scores under U11."""
    if not raw:
        return {}, False
    if not (isinstance(raw, dict) and len(raw) <= 20 and all(
        isinstance(name, str) and 1 <= len(name.strip()) <= 60 and type(value) is int and 0 <= value <= 100
        for name, value in raw.items()
    )):
        return {}, False
    sorted_items = sorted((name.strip(), value) for name, value in raw.items())
    if official_components is None:
        return dict(sorted_items), False
    kept = {name: value for name, value in sorted_items if name.lower() in official_components}
    return kept, len(kept) < len(sorted_items)


_ROW_REASON_CODES = {
    "blank": "ROW_BLANK",
    "unreadable": "ROW_UNREADABLE",
    "absent": "ROW_ABSENT",
    "conflict": "ROW_CONFLICT",
    "unknown_exam_number": "UNKNOWN_EXAM_NUMBER",
    "identity_mismatch": "IDENTITY_MISMATCH",
    "identity_conflict": "IDENTITY_CONFLICT",
    "invalid_identity": "INVALID_IDENTITY",
    "duplicate": "DUPLICATE_ROW",
}


def resolve_rows(academic_year, rows, *, official_components=None):
    identities = {row["exam_number"]: row for row in query("""
        SELECT i.exam_number,i.academic_record_id,COALESCE(i.roster_name_key,r.normalized_name) AS normalized_name
        FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_records r ON r.id=i.academic_record_id
        WHERE i.academic_year_id=%s AND r.provenance='faculty' AND r.replaced_by IS NULL
    """, (academic_year,))}
    grouped = defaultdict(list)
    unsafe = set()
    dispositions = {}
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("row_ref"), str)
                and re.fullmatch(r"page:[1-9][0-9]{0,2}/row:[1-9][0-9]{0,2}", row["row_ref"])
                and row["row_ref"] not in dispositions, 422, "INVALID_ROW_REFERENCE")
        ref = row["row_ref"]
        evidence = {"evidence_key": ref, "row_ref": ref, "disposition": "invalid_identity",
                    "reason_code": "INVALID_IDENTITY"}
        dispositions[ref] = evidence
        exam, name = row.get("exam_number"), row.get("raw_name")
        if not isinstance(exam, str) or not re.fullmatch(r"[0-9]{1,32}", exam) or not isinstance(name, str):
            continue
        identity = identities.get(exam)
        if not identity:
            evidence["disposition"] = "unknown_exam_number"
            evidence["reason_code"] = "UNKNOWN_EXAM_NUMBER"
            continue
        record = identity["academic_record_id"]
        evidence["academic_record_id"] = record
        if not 1 <= len(name) <= 250 or arabic_key(name) != identity["normalized_name"]:
            unsafe.add(record)
            evidence["disposition"] = "identity_mismatch"
            evidence["reason_code"] = "IDENTITY_MISMATCH"
            continue
        state, mark = row.get("state"), row.get("mark")
        if not ((state == "valid" and type(mark) is int and 0 <= mark <= 100)
                or (mark is None and state in ("blank", "unreadable", "absent", "conflict"))):
            state, mark = "unreadable", None
        components, had_ignored = _canonical_components(row.get("components"), official_components)
        evidence["disposition"] = state
        evidence["reason_code"] = (
            _ROW_REASON_CODES.get(state)
            if mark is None
            else ("UNAPPROVED_COMPONENT_FILTERED" if had_ignored else None)
        )
        grouped[record].append((mark, state if mark is None else None, components if mark is not None else {}, ref))
    resolved = {}
    for record, duplicates in grouped.items():
        if record in unsafe:
            for *_, ref in duplicates:
                dispositions[ref]["disposition"] = "identity_conflict"
                dispositions[ref]["reason_code"] = "IDENTITY_CONFLICT"
            continue
        duplicates.sort(key=lambda row: tuple(int(item) for item in re.findall(r"[0-9]+", row[3])))
        mark, reason, components, ref = duplicates[0]
        if any(other[:3] != duplicates[0][:3] for other in duplicates[1:]):
            mark, reason, components = None, "conflict", {}
            for *_, row_ref in duplicates:
                dispositions[row_ref]["disposition"] = "conflict"
                dispositions[row_ref]["reason_code"] = "ROW_CONFLICT"
        else:
            for *_, row_ref in duplicates[1:]:
                dispositions[row_ref]["disposition"] = "duplicate"
                dispositions[row_ref]["reason_code"] = "DUPLICATE_ROW"
        resolved[record] = (mark, reason, components, ref)
    return resolved, dispositions


def store_row_evidence(job_id, attempt, evidence):
    ordered = sorted(evidence, key=lambda item: item["evidence_key"])
    execute("""
        INSERT INTO faheem_mvp.processing_row_evidence
            (job_id,attempt,evidence_key,row_ref,academic_record_id,disposition,
             retained_revision_id,reason_code,retained_row_ref,retained_publication_version)
        SELECT %s,%s,e.* FROM jsonb_to_recordset(%s) AS e(
            evidence_key text,row_ref text,academic_record_id bigint,disposition text,
            retained_revision_id bigint,reason_code text,retained_row_ref text,
            retained_publication_version bigint
        )
    """, (job_id, attempt, json_value(ordered)))


def _effective_fingerprint(grades):
    return digest(encoded({record: (mark, missing, dict(sorted(components.items())))
                           for record, (mark, missing, components) in sorted(grades.items())}))


def scope_fingerprint(scope_id):
    grades = query("""
        SELECT academic_record_id,final_mark,missing_reason,components FROM faheem_mvp.current_grades WHERE scope_id=%s
    """, (scope_id,))
    return _effective_fingerprint({row["academic_record_id"]: (row["final_mark"], row["missing_reason"], row["components"])
                                   for row in grades})


def manifest_matches(job, manifest):
    return isinstance(manifest, dict) and (
        manifest.get("schema_version"), manifest.get("job_id"), manifest.get("attempt"),
        manifest.get("revision_id"), manifest.get("profile_id"),
    ) == ("1.0", job["id"], job["attempt"], job["revision_id"], job["parser_profile_id"])


def _redacted_summary(manifest):
    raw = manifest.get("document_summary")
    if not isinstance(raw, dict):
        return None
    fields = ("pages_total", "pages_checked", "text_layer", "layout_id", "failure_reason",
              "rows_total", "rows_valid", "rows_blank", "rows_absent", "rows_unreadable", "repeated_headers")
    return {key: raw[key] for key in fields if key in raw}


def _apply_identity_intents(scope, job, rows):
    from .identity import audit

    intents = query("""
        SELECT * FROM faheem_mvp.official_identity_intents
        WHERE observation_id=%s AND consumed_at IS NULL ORDER BY row_ref FOR UPDATE
    """, (job["observation_id"],))
    if not intents:
        return
    one("SELECT id FROM faheem_mvp.academic_years WHERE id=%s FOR UPDATE", (scope["academic_year_id"],))
    revision_digest = one("SELECT digest FROM faheem_mvp.source_revisions WHERE id=%s", (job["revision_id"],))["digest"]
    rows_by_ref = {r.get("row_ref"): r for r in rows if isinstance(r, dict) and isinstance(r.get("row_ref"), str)}
    for intent in intents:
        row = rows_by_ref.get(intent["row_ref"])
        require(row and row.get("exam_number") == intent["exam_number"]
                and isinstance(row.get("raw_name"), str)
                and arabic_key(row["raw_name"]) == arabic_key(intent["official_name"]),
                409, "IDENTITY_INTENT_MISMATCH")
        require(not hmac.compare_digest(intent["evidence_origin"], revision_digest),
                409, "CORROBORATION_ORIGIN_NOT_INDEPENDENT")
        require(not one("""
            SELECT 1 FROM faheem_mvp.retired_yearly_exam_identities WHERE academic_year_id=%s AND exam_number=%s
        """, (scope["academic_year_id"], intent["exam_number"])), 409, "IDENTITY_INTENT_CONFLICT")
        normalized = arabic_key(intent["official_name"])
        record = one("SELECT * FROM faheem_mvp.academic_records WHERE university_id=%s FOR UPDATE",
                     (intent["university_id"],))
        if record:
            require(record["provenance"] == "faculty" and record["replaced_by"] is None
                    and record["normalized_name"] == normalized, 409, "IDENTITY_INTENT_CONFLICT")
            record_id = record["id"]
        else:
            record_id = insert("academic_records", {
                "university_id": intent["university_id"], "official_name": intent["official_name"],
                "department_code": intent["department_code"], "normalized_name": normalized, "provenance": "faculty",
            }, returning="id")
        existing_year = one("""
            SELECT academic_record_id,evidence_origin FROM faheem_mvp.yearly_exam_identities
            WHERE academic_year_id=%s AND exam_number=%s FOR UPDATE
        """, (scope["academic_year_id"], intent["exam_number"]))
        if existing_year:
            require(existing_year["academic_record_id"] == record_id, 409, "IDENTITY_INTENT_CONFLICT")
        else:
            require(insert("yearly_exam_identities", {
                "academic_year_id": scope["academic_year_id"], "exam_number": intent["exam_number"],
                "academic_record_id": record_id, "evidence_ref": intent["evidence_ref"],
                "evidence_origin": intent["evidence_origin"], "verified_at": now(), "roster_name_key": normalized,
            }, ignore=True), 409, "IDENTITY_INTENT_CONFLICT")
        execute("""
            UPDATE faheem_mvp.official_identity_intents SET consumed_at=now(),academic_record_id=%s
            WHERE observation_id=%s AND row_ref=%s
        """, (record_id, intent["observation_id"], intent["row_ref"]))
        audit("official_identity_created_in_publication", intent["approved_by"],
              f"{record_id}:{scope['academic_year_id']}:{intent['exam_number']}", intent["evidence_ref"])


@transaction.atomic
def publish_marks(job_id, attempt, manifest, manifest_digest):
    target = one("SELECT scope_id FROM faheem_mvp.processing_jobs WHERE id=%s", (job_id,))
    require(target, 404)
    scope_id = target["scope_id"]
    scope = one("SELECT * FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (scope_id,))
    job = one("SELECT * FROM faheem_mvp.processing_jobs WHERE id=%s FOR UPDATE", (job_id,))
    require(job and job["attempt"] == attempt, 409)
    execution = one("SELECT * FROM faheem_mvp.processing_attempts WHERE job_id=%s AND attempt=%s", (job_id, attempt))
    if execution["terminal_at"] is not None:
        require(hmac.compare_digest(execution["manifest_digest"] or "", manifest_digest), 409)
        return job["state"]
    require(job["state"] in {"queued", "running", "waiting_source"}, 409)
    require(manifest_matches(job, manifest), 422)
    layout_id = None

    def terminal(state, reason, summary=None):
        execute("""
            UPDATE faheem_mvp.processing_jobs SET state=%s, reason=%s, summary=%s, lease_until=NULL,
              next_attempt_at=NULL, updated_at=now() WHERE id=%s
        """, (state, reason, json_value(summary or {}), job_id))
        execute("""
            UPDATE faheem_mvp.processing_attempts SET state=%s, reason=%s, manifest_digest=%s, layout_id=%s, terminal_at=now()
            WHERE job_id=%s AND attempt=%s
        """, (state, reason, manifest_digest, layout_id, job_id, attempt))
        if state == "blocked":
            emit("AdministrativeNotificationRequired", f"processing-blocked:{job_id}:{attempt}",
                 {"code": "PROCESSING_BLOCKED", "operation_id": job_id, "scope_id": scope_id},
                 now() + timedelta(minutes=config("alert_window_minutes")))
        return state

    preferred = source_priority(scope_id)
    if scope["version"] != job["expected_version"] or not preferred or preferred["id"] != job["observation_id"]:
        return terminal("superseded", "SOURCE_OR_VERSION_SUPERSEDED")
    if preferred["availability"] != "available":
        return "waiting_source"
    doc_summary = _redacted_summary(manifest)
    doc_payload = {"document": doc_summary} if doc_summary else {}
    try:
        context_valid = verified_context(job, manifest)
    except Rejected as error:
        return terminal("blocked", error.code, doc_payload or None)
    if not context_valid:
        return terminal("blocked", "DOCUMENT_CONTEXT_INVALID", doc_payload or None)
    layout_id = manifest.get("layout_id")
    profile_schema, _ = approved_profile(job)
    official_components = approved_official_components(profile_schema, layout_id)
    if not one("SELECT 1 FROM faheem_mvp.managed_copies WHERE revision_id=%s AND revoked_at IS NULL", (job["revision_id"],)):
        return "waiting_source"
    rows = manifest.get("rows")
    if not isinstance(rows, list) or len(rows) > 20_000:
        return terminal("blocked", "MANIFEST_ROWS_INVALID", doc_payload or None)
    intent_savepoint = transaction.savepoint()
    try:
        _apply_identity_intents(scope, job, rows)
        candidates, dispositions = resolve_rows(
            scope["academic_year_id"], rows, official_components=official_components,
        )
    except Rejected as error:
        transaction.savepoint_rollback(intent_savepoint)
        return terminal("blocked", error.code, doc_payload or None)
    reliable = sum(row[0] is not None for row in candidates.values())
    summary = {"rows": len(rows), "resolved": len(candidates), "reliable": reliable, **doc_payload}
    previous = {row["academic_record_id"]: row for row in query(
        "SELECT * FROM faheem_mvp.current_grades WHERE scope_id=%s", (scope_id,))}
    changed = {}
    for record, (mark, reason, components, ref) in sorted(candidates.items()):
        prior = previous.get(record)
        row_evidence = dispositions[ref]
        if prior and mark is None:
            continue
        if prior and mark == prior["final_mark"]:
            prior_components = {
                k.strip(): v for k, v in sorted((prior["components"] or {}).items())
                if isinstance(k, str) and k.strip()
            }
            if official_components is not None:
                prior_components = {k: v for k, v in prior_components.items() if k.lower() in official_components}
            merged = dict(sorted((prior_components | components).items()))
            if not config("component_only_updates") or merged == prior_components:
                row_evidence["disposition"] = "unchanged"
                if not config("component_only_updates") and merged != prior_components:
                    row_evidence["reason_code"] = "SAME_FINAL_COMPONENT_DISABLED"
                elif row_evidence.get("reason_code") == "UNAPPROVED_COMPONENT_FILTERED":
                    row_evidence["reason_code"] = "SAME_FINAL_COMPONENT_UNAPPROVED"
                else:
                    row_evidence["reason_code"] = "SAME_FINAL_NO_CHANGE"
                continue
            components = merged
        if reliable:
            changed[record] = (mark, reason, dict(sorted(components.items())), ref)
            row_evidence["disposition"] = "applied"
            if prior and mark == prior["final_mark"]:
                row_evidence["reason_code"] = "SAME_FINAL_COMPONENT_UPDATED"
    for record, prior in sorted(previous.items()):
        candidate = candidates.get(record)
        if record in changed or (candidate and candidate[0] is not None):
            continue
        key = f"record:{record}"
        dispositions[key] = {
            "evidence_key": key,
            "row_ref": candidate[3] if candidate else None,
            "academic_record_id": record,
            "disposition": "fallback_" + candidate[1] if candidate else "fallback_omitted_or_unmatched",
            "retained_revision_id": prior["source_revision_id"],
            "retained_row_ref": prior["source_row_ref"],
            "retained_publication_version": prior["publication_version"],
            "reason_code": (
                "ZERO_RELIABLE_ROWS"
                if reliable == 0
                else (f"ROW_{candidate[1].upper()}" if candidate else "OMITTED_OR_UNMATCHED")
            ),
        }
    if reliable == 0 or not changed:
        transaction.savepoint_rollback(intent_savepoint)
    else:
        transaction.savepoint_commit(intent_savepoint)
    store_row_evidence(job_id, attempt, list(dispositions.values()))
    summary["dispositions"] = dict(Counter(item["disposition"] for item in dispositions.values()))
    if reliable == 0:
        if scope["version"] == 0:
            execute("UPDATE faheem_mvp.publication_scopes SET state='pending' WHERE id=%s", (scope_id,))
            return terminal("pending", "FIRST_PUBLICATION_NO_RELIABLE_ROWS", summary)
        emit("AdministrativeNotificationRequired", f"zero-reliable:{job['observation_id']}", {
            "scope_id": scope_id, "code": "ZERO_RELIABLE_ROWS", "operation_id": job_id,
        }, now() + timedelta(minutes=config("alert_window_minutes")))
        return terminal("no_change", "ZERO_RELIABLE_ROWS", summary)

    execute("UPDATE faheem_mvp.publication_scopes SET accepted_observation_id=%s WHERE id=%s",
            (job["observation_id"], scope_id))
    if not changed:
        return terminal("no_change", "UNCHANGED_EFFECTIVE_SET", summary)
    effective = {record: (row["final_mark"], row["missing_reason"], row["components"])
                 for record, row in previous.items()}
    effective.update({record: (mark, reason, components)
                      for record, (mark, reason, components, _) in changed.items()})
    fingerprint = _effective_fingerprint(effective)

    version = scope["version"] + 1
    committed_at = now()
    insert("publication_versions", {
        "scope_id": scope_id, "version": version, "job_id": job_id,
        "fingerprint": fingerprint, "committed_at": committed_at,
    })
    grade_rows = [
        {"record_id": record, "mark": mark, "reason": reason, "components": dict(sorted(components.items())),
         "row_ref": ref, "evidence_digest": digest(encoded([manifest["profile_id"], ref, manifest_digest]))}
        for record, (mark, reason, components, ref) in sorted(changed.items())
    ]
    execute("""
        INSERT INTO faheem_mvp.current_grades (scope_id, academic_record_id, publication_version, final_mark,
            missing_reason, components, source_revision_id, source_row_ref, evidence_digest)
        SELECT %s,g.record_id,%s,g.mark,g.reason,g.components,%s,g.row_ref,g.evidence_digest
        FROM jsonb_to_recordset(%s) AS g(record_id bigint,mark smallint,reason text,components jsonb,
            row_ref text,evidence_digest text)
        ORDER BY g.record_id
        ON CONFLICT (scope_id, academic_record_id) DO UPDATE SET
            publication_version=EXCLUDED.publication_version, final_mark=EXCLUDED.final_mark,
            missing_reason=EXCLUDED.missing_reason, components=EXCLUDED.components,
            source_revision_id=EXCLUDED.source_revision_id, source_row_ref=EXCLUDED.source_row_ref,
            evidence_digest=EXCLUDED.evidence_digest
    """, (scope_id, version, job["revision_id"], json_value(grade_rows)))
    invalidate_records(changed)
    execute("""
        UPDATE faheem_mvp.publication_scopes SET version=%s, state='published', fingerprint=%s, committed_at=%s WHERE id=%s
    """, (version, fingerprint, committed_at, scope_id))
    execute("""
        UPDATE faheem_mvp.managed_copies SET revoked_at=now() WHERE revoked_at IS NULL AND revision_id<>%s
        AND revision_id IN (SELECT r.id FROM faheem_mvp.source_revisions r
        JOIN faheem_mvp.drive_files f ON f.id=r.file_id WHERE f.scope_id=%s)
    """, (job["revision_id"], scope_id))
    execute("UPDATE faheem_mvp.processing_artifacts SET expires_at=now() WHERE job_id=%s AND attempt=%s", (job_id, attempt))
    emit("MarksPublicationCommitted", f"publication:{scope_id}:{version}", {
        "scope_id": scope_id, "version": version, "record_ids": sorted(changed),
    })
    return terminal("published", "EFFECTIVE_SET_CHANGED", summary)


_MARKS_SOURCE_POLICIES = {"enrolled_or_graded", "linked_faculty"}


def marks_source_policy():
    raw = (config("marks_source_disclosure") or "").strip().lower()
    return raw if raw in _MARKS_SOURCE_POLICIES else ""


def _marks_source_copy(account, scope_id, policy="enrolled_or_graded"):
    from .identity import student_query

    rows = student_query("""
        WITH linked AS (
            SELECT r.id
            FROM faheem_mvp.academic_account_links l
            JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
            WHERE l.account_id=(SELECT account_id FROM request_account)
              AND l.ended_at IS NULL AND r.provenance='faculty' AND r.replaced_by IS NULL
        )
        SELECT (SELECT id FROM linked) AS record_id,
               CASE WHEN %s='linked_faculty' THEN (SELECT id FROM linked) IS NOT NULL
                    ELSE EXISTS (SELECT 1 FROM faheem_mvp.current_grades g
                                 WHERE g.scope_id=%s AND g.academic_record_id=(SELECT id FROM linked))
                         OR EXISTS (SELECT 1 FROM faheem_mvp.assessment_enrollments e
                                    WHERE e.scope_id=%s AND e.academic_record_id=(SELECT id FROM linked))
               END AS authorized,
               s.state AS scope_state, m.id AS copy_id, m.provider_id, m.revoked_at,
               r.digest, r.byte_size, y.start_year
        FROM faheem_mvp.publication_scopes s
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        LEFT JOIN faheem_mvp.source_metadata_observations o ON o.id=s.accepted_observation_id
        LEFT JOIN faheem_mvp.source_revisions r ON r.id=o.revision_id
        LEFT JOIN faheem_mvp.managed_copies m ON m.revision_id=r.id
        WHERE s.id=%s
    """, (policy, scope_id, scope_id, scope_id), account=account)
    row = rows[0] if rows else None
    require(row, 404)
    require(row["record_id"] is not None and row["authorized"], 403, "MARKS_SOURCE_FORBIDDEN")
    require(row["scope_state"] == "published" and row["provider_id"] and row["revoked_at"] is None, 404)
    return row


def download_marks_source(account, scope_id, drive=None):
    """Serve the verified current managed copy of a published marks scope under U05 disclosure policy."""
    from .identity import audit

    require(config("academic_reads"), 503)
    policy = marks_source_policy()
    require(policy, 403, "MARKS_SOURCE_DISCLOSURE_DISABLED")
    copy = _marks_source_copy(account, scope_id, policy=policy)
    drive = drive or GoogleDrive(budget_seconds=20)
    provider, checksum, size, year = copy["provider_id"], copy["digest"], copy["byte_size"], copy["start_year"]
    body = None
    try:
        if drive.verified_copy(provider, checksum, size, year=year):
            body = drive.bytes(provider, managed=True)
    except (GoogleAuthError, OSError, RuntimeError, ValueError, httpx.HTTPError):
        pass
    current = _marks_source_copy(account, scope_id, policy=policy)
    require((provider, checksum, size) == (current["provider_id"], current["digest"], current["byte_size"]),
            503, "MANAGED_COPY_UNAVAILABLE")
    if body is None or len(body) != size or not hmac.compare_digest(checksum, digest(body)):
        emit("AdministrativeNotificationRequired", f"copy:marks:{copy['copy_id']}:{now().date()}", {
            "code": "MANAGED_COPY_UNAVAILABLE", "operation_id": copy["copy_id"],
        }, now() + timedelta(minutes=config("alert_window_minutes")))
        raise Rejected(503, "MANAGED_COPY_UNAVAILABLE")
    audit("marks_source_pdf_downloaded", account, scope_id, policy)
    return body
