import hmac
import re
from collections import Counter, defaultdict
from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.utils.timezone import now

from .parser_scope import verified_context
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
            result=derived_academic_states.result-'effective_courses'
    """, (records,))
    execute("""
        UPDATE faheem_mvp.annual_academic_evaluations SET result=result-'effective_courses'
        WHERE academic_record_id=ANY(%s::bigint[]) AND result ? 'effective_courses'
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


def resolve_rows(academic_year, rows):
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
        evidence = {"evidence_key": ref, "row_ref": ref, "disposition": "invalid_identity"}
        dispositions[ref] = evidence
        exam, name = row.get("exam_number"), row.get("raw_name")
        if not isinstance(exam, str) or not re.fullmatch(r"[0-9]{1,32}", exam) or not isinstance(name, str):
            continue
        identity = identities.get(exam)
        if not identity:
            evidence["disposition"] = "unknown_exam_number"
            continue
        record = identity["academic_record_id"]
        evidence["academic_record_id"] = record
        if not 1 <= len(name) <= 250 or arabic_key(name) != identity["normalized_name"]:
            unsafe.add(record)
            evidence["disposition"] = "identity_mismatch"
            continue
        state, mark = row.get("state"), row.get("mark")
        if not ((state == "valid" and type(mark) is int and 0 <= mark <= 100)
                or (mark is None and state in ("blank", "unreadable", "absent", "conflict"))):
            state, mark = "unreadable", None
        components = row.get("components") or {}
        if not (isinstance(components, dict) and len(components) <= 20 and all(
            len(name) <= 60 and type(value) is int and 0 <= value <= 100
            for name, value in components.items()
        )):
            components = {}
        evidence["disposition"] = state
        grouped[record].append((mark, state if mark is None else None, components if mark is not None else {}, ref))
    resolved = {}
    for record, duplicates in grouped.items():
        if record in unsafe:
            for *_, ref in duplicates:
                dispositions[ref]["disposition"] = "identity_conflict"
            continue
        duplicates.sort(key=lambda row: tuple(int(item) for item in re.findall(r"[0-9]+", row[3])))
        mark, reason, components, ref = duplicates[0]
        if any(other[:3] != duplicates[0][:3] for other in duplicates[1:]):
            mark, reason, components = None, "conflict", {}
            for *_, row_ref in duplicates:
                dispositions[row_ref]["disposition"] = "conflict"
        else:
            for *_, row_ref in duplicates[1:]:
                dispositions[row_ref]["disposition"] = "duplicate"
        resolved[record] = (mark, reason, components, ref)
    return resolved, dispositions


def store_row_evidence(job_id, attempt, evidence):
    execute("""
        INSERT INTO faheem_mvp.processing_row_evidence
            (job_id,attempt,evidence_key,row_ref,academic_record_id,disposition,retained_revision_id)
        SELECT %s,%s,e.* FROM jsonb_to_recordset(%s) AS e(evidence_key text,row_ref text,
            academic_record_id bigint,disposition text,retained_revision_id bigint)
    """, (job_id, attempt, json_value(evidence)))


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
    try:
        context_valid = verified_context(job, manifest)
    except Rejected as error:
        return terminal("blocked", error.code)
    if not context_valid:
        return terminal("blocked", "DOCUMENT_CONTEXT_INVALID")
    layout_id = manifest.get("layout_id")
    if not one("SELECT 1 FROM faheem_mvp.managed_copies WHERE revision_id=%s AND revoked_at IS NULL", (job["revision_id"],)):
        return "waiting_source"
    rows = manifest.get("rows")
    if not isinstance(rows, list) or len(rows) > 20_000:
        return terminal("blocked", "MANIFEST_ROWS_INVALID")
    try:
        candidates, dispositions = resolve_rows(scope["academic_year_id"], rows)
    except Rejected as error:
        return terminal("blocked", error.code)
    reliable = sum(row[0] is not None for row in candidates.values())
    summary = {"rows": len(rows), "resolved": len(candidates), "reliable": reliable}
    previous = {row["academic_record_id"]: row for row in query(
        "SELECT * FROM faheem_mvp.current_grades WHERE scope_id=%s", (scope_id,))}
    changed = {}
    for record, (mark, reason, components, ref) in candidates.items():
        prior = previous.get(record)
        if prior and mark is None:
            continue
        if prior and mark == prior["final_mark"]:
            components = prior["components"] | components
            if components == prior["components"]:
                dispositions[ref]["disposition"] = "unchanged"
                continue
        if reliable:
            changed[record] = (mark, reason, components, ref)
            dispositions[ref]["disposition"] = "applied"
    for record, prior in previous.items():
        candidate = candidates.get(record)
        if record in changed or (candidate and candidate[0] is not None):
            continue
        key = f"record:{record}"
        dispositions[key] = {
            "evidence_key": key, "row_ref": candidate[3] if candidate else None, "academic_record_id": record,
            "disposition": "fallback_" + candidate[1] if candidate else "fallback_omitted_or_unmatched",
            "retained_revision_id": prior["source_revision_id"],
        }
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
        {"record_id": record, "mark": mark, "reason": reason, "components": components, "row_ref": ref,
         "evidence_digest": digest(encoded([manifest["profile_id"], ref, manifest_digest]))}
        for record, (mark, reason, components, ref) in changed.items()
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
