from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.conf import settings
from django.db import DatabaseError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils.timezone import now

from .. import identity, identity_repair, ingestion, operations
from ..ingestion import _known_candidates_unchanged, artifact_path, prepare_marks, process_marks
from ..operations import dispatch_events, resend, send_alerts
from ..parser_scope import register_profile, verified_context
from ..publication import publish_marks
from ..support import arabic_key, digest, encoded, execute, insert, json_value, one, query, unseal


class PublicationFixture:
    context = {"course": "البرمجة", "calendar_year": "2025-2026", "session": "الأولى", "final_column": "النهائية"}

    def seed(self):
        course = insert("courses", {"code": "SYNTH-MARKS", "name": "البرمجة", "original_study_year_id": 1}, returning="id")
        self.year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        session = insert("exam_sessions", {"academic_year_id": self.year, "label": "الأولى", "official_order": 1}, returning="id")
        period = {"course_id": course, "academic_year_id": self.year}
        insert("course_offerings", period)
        slot = {**period, "exam_session_id": session}
        insert("assessment_slots", slot)
        self.scope = insert("publication_scopes", slot, returning="id")
        register_profile({"profile_id": "test-profile", "scope_id": self.scope, "evidence_ref": "synthetic",
                          "schema": {"context": {key: {"text": value} for key, value in self.context.items()}}})
        insert("faculty_roots", {"id": "test-root", "academic_year_id": self.year, "scope_id": self.scope,
              "parser_profile_id": "test-profile", "evidence_ref": "synthetic", "approved_at": now()})
        self.records = {}
        for number in range(1, 6):
            name = f"طالب {number}"
            record = insert("academic_records", {"official_name": name, "normalized_name": arabic_key(name),
                            "provenance": "faculty"}, returning="id")
            self.records[number] = record
            insert("yearly_exam_identities", {"academic_year_id": self.year, "exam_number": str(number),
                   "academic_record_id": record, "evidence_ref": "synthetic-roster", "verified_at": now()})

    def observe(self, name, day, version=1, revision=None, availability="available"):
        insert("drive_files", {"root_id": "test-root", "provider_id": name, "scope_id": self.scope,
               "parent_id": "test-root", "name": name + ".pdf", "availability": availability}, ignore=True)
        file = one("SELECT id FROM faheem_mvp.drive_files WHERE provider_id=%s", (name,))["id"]
        execute("UPDATE faheem_mvp.drive_files SET availability=%s WHERE id=%s", (availability, file))
        if not revision:
            revision = insert("source_revisions", {"file_id": file, "digest": digest(name), "byte_size": 100,
                              "snapshot_ref": uuid4()}, returning="id")
            insert("managed_copies", {"revision_id": revision, "provider_id": f"copy-{name}", "verified_at": now()})
        insert("source_metadata_observations", {"file_id": file, "revision_id": revision, "provider_version": version,
               "modified_at": f"2025-10-{day:02}", "created_at": "2025-09-01", "discovery_order": revision}, ignore=True)
        return revision, file

    @staticmethod
    def row(student, mark, components=None, reference=None, state="blank"):
        return {"exam_number": str(student), "raw_name": f"طالب {student}", "row_ref": f"page:1/row:{reference or student}",
                "mark": mark, "state": "valid" if mark is not None else state, "components": components or {}}

    def prepare(self):
        item = prepare_marks(self.scope)
        self.assertIsNotNone(item)
        return one("SELECT * FROM faheem_mvp.processing_jobs WHERE id=%s", (item,))

    def finish(self, job, rows, context=True, *, layout=None):
        manifest = {"schema_version": "1.0", "job_id": job["id"], "attempt": job["attempt"],
                    "revision_id": job["revision_id"], "profile_id": job["parser_profile_id"],
                    "context_verified": context, "page_context": [self.context], "rows": rows}
        if layout:
            manifest["layout_id"] = layout
        return publish_marks(job["id"], job["attempt"], manifest, digest(encoded(manifest)))

    def grades(self):
        return query("SELECT * FROM faheem_mvp.current_grades WHERE scope_id=%s ORDER BY academic_record_id", (self.scope,))

    @staticmethod
    def events(event):
        return one("SELECT count(*) AS total FROM faheem_mvp.outbox_events WHERE type=%s", (event,))["total"]


@skipUnless(connection.vendor == "postgresql", "MVP publication requires PostgreSQL")
class OfficialMarksTest(PublicationFixture, TestCase):
    def setUp(self):
        self.seed()

    def test_scoped_alternate_layout_is_verified_and_recorded_in_the_attempt(self):
        alternate = {**self.context, "final_column": "العلامة النهائية"}
        schema = {"study_year": 1, "layouts": {
            key: {"context": {field: {"text": value} for field, value in context.items()}}
            for key, context in (("first", alternate), ("second", self.context))
        }}
        with self.assertRaisesRegex(Exception, "PARSER_STUDY_YEAR_MISMATCH"):
            register_profile({"profile_id": "bad-year", "scope_id": self.scope, "evidence_ref": "synthetic-layout",
                              "schema": {**schema, "study_year": 4}})
        register_profile({"profile_id": "test-layouts", "scope_id": self.scope, "evidence_ref": "synthetic-layout", "schema": schema})
        execute("UPDATE faheem_mvp.faculty_roots SET parser_profile_id='test-layouts' WHERE id='test-root'")
        self.observe("approved-alternate-layout", 1)
        job = self.prepare()
        manifest = {"context_verified": True, "page_context": [self.context]}
        self.assertFalse(verified_context(job, manifest))
        self.assertFalse(verified_context(job, {**manifest, "layout_id": "unknown"}))
        self.assertFalse(verified_context(job, {**manifest, "layout_id": "first"}))
        self.assertEqual("published", self.finish(job, [self.row(1, 78)], layout="second"))
        evidence = one("SELECT layout_id FROM faheem_mvp.processing_attempts WHERE job_id=%s", (job["id"],))
        self.assertEqual("second", evidence["layout_id"])

    def test_ac_01_to_05_and_11_mixed_correction_keeps_fallback_and_provenance(self):
        first, _ = self.observe("first", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 65, {"written": 25}),
                                                                   self.row(2, 80), self.row(3, 70)]))
        correction, _ = self.observe("correction", 2)
        job = self.prepare()
        rows = [self.row(1, 75), self.row(2, None), self.row(3, 95), self.row(3, 45, reference=6),
                self.row(4, 0), self.row(5, None, state="unreadable")]
        self.assertEqual("published", self.finish(job, rows))
        self.assertEqual("published", self.finish(job, rows))
        grades = self.grades()
        self.assertEqual([75, 80, 70, 0, None], [grade["final_mark"] for grade in grades])
        self.assertEqual(first, grades[1]["source_revision_id"])
        self.assertEqual(correction, grades[0]["source_revision_id"])
        self.assertEqual({}, grades[0]["components"])
        self.assertEqual("unreadable", grades[4]["missing_reason"])
        self.observe("same-results", 3)
        self.assertEqual("no_change", self.finish(self.prepare(), list(reversed(rows))))
        self.assertEqual(2, one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["version"])
        self.assertEqual(2, self.events("MarksPublicationCommitted"))

    def test_ac_06_to_09_context_priority_unavailable_and_confirmed_deletion(self):
        first, _ = self.observe("first", 2)
        self.assertEqual("blocked", self.finish(self.prepare(), [self.row(1, 99)], context=False))
        self.assertFalse(self.grades())
        replacement, _ = self.observe("replacement", 1)
        job = self.prepare()
        self.observe("first", 3, 2, first, "unavailable")
        self.assertIsNone(prepare_marks(self.scope))
        self.assertEqual("superseded", self.finish(job, [self.row(1, 51)]))
        _, leading = self.observe("first", 3, 2, first)
        job = self.prepare()
        execute("UPDATE faheem_mvp.drive_files SET availability='deleted' WHERE id=%s", (leading,))
        self.assertEqual("superseded", self.finish(job, [self.row(1, 95)]))
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 51)]))
        self.assertEqual(replacement, self.grades()[0]["source_revision_id"])

    def test_ac_10_12_13_and_15_pending_alert_and_refresh_replay(self):
        self.observe("first", 1)
        self.assertEqual("pending", self.finish(self.prepare(), [self.row(1, None)]))
        self.assertEqual(0, self.events("MarksPublicationCommitted"))
        self.observe("marked", 2)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 0)]))
        dispatch_events()
        dispatch_events()
        def projection():
            return one("SELECT * FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s", (self.records[1],))
        self.assertEqual(1, projection()["computed_revision"])
        self.observe("correction", 3)
        job = self.prepare()
        self.assertEqual("no_change", self.finish(job, [self.row(1, None)]))
        self.assertEqual("no_change", self.finish(job, [self.row(1, None)]))
        self.assertEqual(1, self.events("AdministrativeNotificationRequired"))
        self.assertEqual(1, self.events("MarksPublicationCommitted"))
        self.observe("new-correction", 4)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 12)]))
        self.assertEqual(1, projection()["computed_revision"])
        self.assertIsNotNone(projection()["result"])
        dispatch_events()
        self.assertEqual(2, projection()["computed_revision"])

    def test_extraction_worker_verifies_private_manifest_and_publishes_via_core(self):
        body = b"%PDF-1.7 synthetic-worker-fixture"
        revision, _ = self.observe("worker-pdf", 1)
        ref = str(uuid4())
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s,snapshot_ref=%s WHERE id=%s",
                (digest(body), len(body), ref, revision))
        drive = Mock()
        drive.metadata.return_value = {"version": "1", "mimeType": "application/pdf", "parents": ["test-root"], "trashed": False}
        drive.verified_copy.return_value = True
        calls = []
        manifest_raw = [None]
        manifest_digest = [None]
        poll_count = [0]

        def extract(url, path, secret, payload, *, timeout):
            calls.append(path)
            if path == "/v1/extract/jobs":
                result = {key: payload[key] for key in (
                    "schema_version", "job_id", "attempt", "correlation_id",
                    "profile_id", "profile_digest", "revision_id", "pdf_digest",
                )}
                result.update(context_verified=True, page_context=[self.context],
                              document_summary={"pages_total": 1, "pages_checked": 1, "text_layer": True,
                                                "layout_id": None, "failure_reason": None, "rows_total": 2,
                                                "rows_valid": 1, "rows_blank": 0, "rows_absent": 0,
                                                "rows_unreadable": 0, "repeated_headers": 0},
                              rows=[self.row(1, 0), self.row(99, 55)])
                manifest_raw[0] = encoded(result).encode()
                manifest_digest[0] = digest(manifest_raw[0])
                return Mock(status_code=202, json=Mock(return_value={
                    "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                    "correlation_id": payload["correlation_id"], "status": "accepted", "sequence": 1,
                }))
            if path == "/v1/extract/status":
                poll_count[0] += 1
                if poll_count[0] == 1:
                    return Mock(status_code=200, json=Mock(return_value={
                        "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                        "correlation_id": payload["correlation_id"], "status": "running", "sequence": 2,
                    }))
                return Mock(status_code=200, json=Mock(return_value={
                    "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                    "correlation_id": payload["correlation_id"], "status": "completed", "sequence": 3,
                    "artifact_ref": "art-worker-1", "artifact_digest": manifest_digest[0],
                }))
            if path == "/v1/extract/artifact":
                return Mock(status_code=200, content=manifest_raw[0])
            raise AssertionError(f"Unexpected path {path}")

        job = self.prepare()
        queue = Mock()
        with TemporaryDirectory() as private_root, override_settings(MVP_PRIVATE_ROOT=Path(private_root), MVP_CONFIG={
            **settings.MVP_CONFIG, "official_ingestion": True, "ingestion_token": "synthetic-token",
        }), patch("apps.mvp.ingestion.request_json", side_effect=extract):
            snapshots = Path(private_root, "snapshots")
            snapshots.mkdir()
            (snapshots / f"{ref}.pdf").write_bytes(body)
            # Step 1: accepted -> releases worker cleanly on same attempt ('extracting', lease_until IS NULL).
            process_marks(job["id"], drive)
            yielded = one("SELECT state,attempt,lease_until FROM faheem_mvp.processing_jobs WHERE id=%s", (job["id"],))
            self.assertEqual(("extracting", 1, None), (yielded["state"], yielded["attempt"], yielded["lease_until"]))
            # Step 2: still running -> yields again without creating attempt 2.
            execute("UPDATE faheem_mvp.processing_jobs SET next_attempt_at=now()-interval '1 second' WHERE id=%s", (job["id"],))
            operations.dispatch_marks(queue)
            self.assertEqual(job["id"], queue.eval.call_args.args[-1])
            process_marks(job["id"], drive)
            self.assertEqual(("extracting", 1), tuple(one("SELECT state,attempt FROM faheem_mvp.processing_jobs WHERE id=%s", (job["id"],)).values()))
            # Step 3: completed -> pulls checksummed artifact and publishes atomically on attempt 1.
            execute("UPDATE faheem_mvp.processing_jobs SET next_attempt_at=now()-interval '1 second' WHERE id=%s", (job["id"],))
            process_marks(job["id"], drive)
            artifact = next(Path(private_root, "manifests").rglob("*.enc"))
            self.assertEqual(artifact.name.split(".")[0], digest(unseal(artifact.read_bytes())))
            operations.run_retention(drive)
            self.assertFalse(artifact.exists())
        self.assertEqual(["/v1/extract/jobs", "/v1/extract/status", "/v1/extract/status", "/v1/extract/artifact"], calls)
        self.assertEqual("published", one("SELECT state FROM faheem_mvp.processing_jobs WHERE id=%s", (job["id"],))["state"])
        self.assertEqual(0, self.grades()[0]["final_mark"])
        self.assertEqual(digest(body), one("SELECT source_digest FROM faheem_mvp.processing_artifacts WHERE job_id=%s", (job["id"],))["source_digest"])
        # Durable row evidence remains inspectable even after encrypted temporary manifest expires.
        evidence = operations.export_processing_evidence(job["id"])
        self.assertEqual({"applied", "unknown_exam_number"}, {row["disposition"] for row in evidence["row_dispositions"]})
        self.assertEqual(1, evidence["operation"]["committed_version"])

    def test_q197_reconciles_lost_remote_job_and_persists_blocked_document_summary(self):
        body = b"%PDF-1.7 synthetic-image-only-fixture"
        revision, _ = self.observe("scan-only-pdf", 1)
        ref = str(uuid4())
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s,snapshot_ref=%s WHERE id=%s",
                (digest(body), len(body), ref, revision))
        drive = Mock()
        drive.metadata.return_value = {"version": "1", "mimeType": "application/pdf", "parents": ["test-root"], "trashed": False}
        drive.verified_copy.return_value = True
        step = [0]
        blocked_raw = [None]

        def remote(url, path, secret, payload, *, timeout):
            step[0] += 1
            if path == "/v1/extract/jobs" and step[0] == 1:
                return Mock(status_code=202, json=Mock(return_value={
                    "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                    "correlation_id": payload["correlation_id"], "status": "accepted", "sequence": 1,
                }))
            if path == "/v1/extract/status":
                return Mock(status_code=404, json=Mock(return_value={"code": "EXTRACTION_JOB_NOT_FOUND"}))
            if path == "/v1/extract/jobs":
                manifest = {
                    "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                    "correlation_id": payload["correlation_id"], "revision_id": payload["revision_id"],
                    "profile_id": payload["profile_id"], "profile_digest": payload["profile_digest"],
                    "pdf_digest": payload["pdf_digest"], "context_verified": False, "rows": [],
                    "document_summary": {"pages_total": 2, "pages_checked": 0, "text_layer": False,
                                         "layout_id": None, "failure_reason": "IMAGE_ONLY_PDF_UNSUPPORTED",
                                         "rows_total": 0, "rows_valid": 0, "rows_blank": 0,
                                         "rows_absent": 0, "rows_unreadable": 0, "repeated_headers": 0},
                }
                blocked_raw[0] = encoded(manifest).encode()
                return Mock(status_code=202, json=Mock(return_value={
                    "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                    "correlation_id": payload["correlation_id"], "status": "completed", "sequence": 3,
                    "artifact_ref": "art-blocked", "artifact_digest": digest(blocked_raw[0]),
                }))
            if path == "/v1/extract/artifact":
                return Mock(status_code=200, content=blocked_raw[0])
            raise AssertionError(f"Unexpected path {path}")

        job = self.prepare()
        with TemporaryDirectory() as private_root, override_settings(MVP_PRIVATE_ROOT=Path(private_root), MVP_CONFIG={
            **settings.MVP_CONFIG, "official_ingestion": True, "ingestion_token": "synthetic-token",
        }), patch("apps.mvp.ingestion.request_json", side_effect=remote):
            snapshots = Path(private_root, "snapshots")
            snapshots.mkdir()
            (snapshots / f"{ref}.pdf").write_bytes(body)
            process_marks(job["id"], drive)
            execute("UPDATE faheem_mvp.processing_jobs SET next_attempt_at=now()-interval '1 second' WHERE id=%s", (job["id"],))
            process_marks(job["id"], drive)
            self.assertEqual("waiting_source", one("SELECT state FROM faheem_mvp.processing_jobs WHERE id=%s", (job["id"],))["state"])
            execute("UPDATE faheem_mvp.processing_jobs SET next_attempt_at=now()-interval '1 second' WHERE id=%s", (job["id"],))
            process_marks(job["id"], drive)
        blocked = one("SELECT state,reason,summary FROM faheem_mvp.processing_jobs WHERE id=%s", (job["id"],))
        self.assertEqual(("blocked", "DOCUMENT_CONTEXT_INVALID"), (blocked["state"], blocked["reason"]))
        self.assertEqual("IMAGE_ONLY_PDF_UNSUPPORTED", blocked["summary"]["document"]["failure_reason"])

    def test_ac_14_unknown_telegram_delivery_requires_manual_resend(self):
        send = Mock(side_effect=["unknown", "sent"])
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "alert_window_minutes": 0, "telegram_token": "test"}):
            self.observe("first", 1)
            self.finish(self.prepare(), [self.row(1, 65)])
            self.observe("correction", 2)
            self.finish(self.prepare(), [self.row(1, None)])
            insert("telegram_admins", {"telegram_id": 4242, "role": "admin", "scopes": json_value(["alerts"])})
            dispatch_events()
            send_alerts(send)
            prior = one("SELECT * FROM faheem_mvp.notification_attempts")
            self.assertEqual("unknown", prior["state"])
            dispatch_events()
            send_alerts(send)
            self.assertEqual(1, send.call_count)
            resend(4242, prior["id"], "CONFIRM_UNKNOWN:fixture", True)
            send_alerts(send)
            self.assertEqual(2, send.call_count)
            self.assertEqual("sent", one("SELECT state FROM faheem_mvp.notification_attempts WHERE attempt_kind='manual'")["state"])

    def test_ac_04_same_exam_number_in_another_year_cannot_resolve_the_current_row(self):
        year = insert("academic_years", {"start_year": 2026, "label": "2026-2027"}, returning="id")
        name = "طالب للسنة التالية"
        student = insert("academic_records", {"official_name": name, "normalized_name": arabic_key(name),
                         "provenance": "faculty"}, returning="id")
        insert("yearly_exam_identities", {"academic_year_id": year, "exam_number": "1", "academic_record_id": student,
                                        "evidence_ref": "synthetic-next-year-roster", "verified_at": now()})
        self.observe("first", 1)
        self.assertEqual("published", self.finish(self.prepare(), [{**self.row(1, 99), "raw_name": name}, self.row(2, 65)]))
        self.assertEqual([self.records[2]], [grade["academic_record_id"] for grade in self.grades()])

    def test_invalid_replacement_keeps_committed_mark_and_stale_priority_cannot_republish(self):
        old, _ = self.observe("old", 1)
        current, _ = self.observe("current", 2)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 75)]))
        self.observe("current", 3, 2, current)
        self.assertEqual("blocked", self.finish(self.prepare(), [self.row(1, 99)], context=False))
        self.assertIsNone(prepare_marks(self.scope))
        self.observe("current", 1, 3, current, "deleted")
        self.assertIsNone(prepare_marks(self.scope))
        self.assertEqual(75, self.grades()[0]["final_mark"])
        self.assertNotEqual(old, self.grades()[0]["source_revision_id"])

    def test_equal_final_updates_reliable_components_and_retains_redacted_fallback_evidence(self):
        self.observe("marks", 1)
        self.finish(self.prepare(), [self.row(1, 75, {"written": 25, "lab": 20}), self.row(2, 80)])
        self.observe("correction", 2)
        job = self.prepare()
        self.assertEqual("published", self.finish(job, [
            self.row(1, 75, {"written": 30}), self.row(2, None), self.row(421, 91),
        ]))
        self.assertEqual({"written": 30, "lab": 20}, self.grades()[0]["components"])
        self.assertEqual(80, self.grades()[1]["final_mark"])
        evidence = query("SELECT disposition FROM faheem_mvp.processing_row_evidence WHERE job_id=%s", (job["id"],))
        self.assertEqual({"applied", "blank", "unknown_exam_number", "fallback_blank"},
                         {row["disposition"] for row in evidence})

    def test_u11_component_only_flag_controls_same_final_publication_effect(self):
        self.observe("marks-base", 1)
        self.finish(self.prepare(), [self.row(1, 75, {"written": 25})])
        self.observe("marks-comp", 2)
        job = self.prepare()
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "component_only_updates": False}):
            self.assertEqual("no_change", self.finish(job, [self.row(1, 75, {"written": 30})]))
        self.assertEqual(1, one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["version"])
        self.assertEqual({"written": 25}, self.grades()[0]["components"])
        self.assertEqual(1, self.events("MarksPublicationCommitted"))
        dispositions = {row["disposition"] for row in query("SELECT disposition FROM faheem_mvp.processing_row_evidence WHERE job_id=%s", (job["id"],))}
        self.assertEqual({"unchanged"}, dispositions)

    def test_error_during_accepted_write_rolls_back_publication_grades_identities_and_outbox(self):
        insert("telegram_admins", {"telegram_id": 42, "role": "super_admin", "scopes": json_value([])})
        rev_digest = digest("rollback-pdf")
        rev, _ = self.observe("rollback-pdf", 1)
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s WHERE id=%s", (rev_digest, rev))
        first = self.prepare()
        unknown_row = {"exam_number": "99", "raw_name": "طالب تراجع", "row_ref": "page:1/row:2",
                       "mark": 88, "state": "valid", "components": {}}
        self.assertEqual("pending", self.finish(first, [unknown_row]))
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_claims": True, "official_ingestion": True}):
            identity_repair.stage_identity_intent(
                42, first["id"], "page:1/row:2", "99", "U-099", "طالب تراجع", "card-99", digest("card-99"),
            )
            operations.reextract(42, first["id"], "retry-rollback")
            retry_job = self.prepare()
            with patch("apps.mvp.publication.invalidate_records", side_effect=DatabaseError("injected failure")):
                with self.assertRaises(DatabaseError):
                    self.finish(retry_job, [self.row(1, 70), unknown_row])
        self.assertEqual(0, one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["version"])
        self.assertEqual([], self.grades())
        self.assertIsNone(one("SELECT id FROM faheem_mvp.academic_records WHERE university_id='U-099'"))
        self.assertEqual(0, self.events("MarksPublicationCommitted"))

    def test_marks_source_download_enforces_u05_audience_active_revision_and_keeps_results_readable(self):
        body = b"%PDF-1.7-official-source"
        rev, _ = self.observe("official-src", 1)
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s WHERE id=%s",
                (digest(body), len(body), rev))
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 83)]))
        acc1 = insert("student_accounts", {"phone": "0912345681", "display_name": "Authorized",
                                           "phone_evidence_ref": "proof-1", "password_hash": "unused"}, returning="id")
        acc2 = insert("student_accounts", {"phone": "0912345682", "display_name": "Other",
                                           "phone_evidence_ref": "proof-2", "password_hash": "unused"}, returning="id")
        insert("academic_account_links", {"account_id": acc1, "academic_record_id": self.records[1], "evidence_ref": "ok"})
        insert("academic_account_links", {"account_id": acc2, "academic_record_id": self.records[5], "evidence_ref": "ok"})
        tok1, tok2 = identity._new_session(acc1), identity._new_session(acc2)
        session = self.client.session
        session["student_token"] = tok1
        session.save()

        api_url = f"/api/v1/student/results/{self.scope}/source"
        web_url = f"/results/{self.scope}/source"
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True, "marks_source_disclosure": ""}):
            self.assertEqual(403, self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok1}").status_code)
            self.assertEqual(403, self.client.get(web_url).status_code)
            self.assertEqual(83, self.client.get("/api/v1/student/results", HTTP_AUTHORIZATION=f"Bearer {tok1}").json()["attempts"][0]["final_mark"])
            self.assertNotIn(web_url, self.client.get(f"/report/{self.scope}").content.decode())

        for disabled_val in ("disabled", "none", "admin_only", "false"):
            with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True,
                                           "marks_source_disclosure": disabled_val}):
                self.assertEqual(403, self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok1}").status_code)

        drive = Mock()
        drive.verified_copy.return_value = True
        drive.bytes.return_value = body
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True,
                                       "marks_source_disclosure": "enrolled_or_graded"}), \
                patch("apps.mvp.publication.GoogleDrive", return_value=drive):
            self.assertEqual(403, self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok2}").status_code)
            ok_api = self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok1}")
            self.assertEqual(200, ok_api.status_code)
            self.assertEqual(body, ok_api.content)
            self.assertEqual(body, self.client.get(web_url).content)
            self.assertIn(web_url, self.client.get(f"/report/{self.scope}").content.decode())
            self.assertIsNotNone(one("SELECT 1 FROM faheem_mvp.security_audit WHERE action='marks_source_pdf_downloaded' AND actor_id=%s", (acc1,)))

            # linked_faculty policy authorizes acc2 (verified faculty link) while keeping provisional accounts blocked.
            acc3 = insert("student_accounts", {"phone": "0912345683", "display_name": "Provisional",
                                               "phone_evidence_ref": "proof-3", "password_hash": "unused"}, returning="id")
            prov_rec = insert("academic_records", {"official_name": "Provisional", "normalized_name": "provisional",
                                                   "provenance": "user_submitted"}, returning="id")
            insert("academic_account_links", {"account_id": acc3, "academic_record_id": prov_rec, "evidence_ref": "self-declaration"})
            tok3 = identity._new_session(acc3)
            with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True,
                                           "marks_source_disclosure": "linked_faculty"}):
                self.assertEqual(200, self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok2}").status_code)
                self.assertEqual(403, self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok3}").status_code)

            drive.verified_copy.return_value = False
            outage = self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok1}")
            self.assertEqual(503, outage.status_code)
            self.assertEqual("60", outage.headers["Retry-After"])
            self.assertEqual("no-store", outage.headers["Cache-Control"])
            self.assertEqual({"detail": "MANAGED_COPY_UNAVAILABLE"}, outage.json())
            self.assertEqual(83, self.client.get("/api/v1/student/results", HTTP_AUTHORIZATION=f"Bearer {tok1}").json()["attempts"][0]["final_mark"])

            execute("UPDATE faheem_mvp.managed_copies SET revoked_at=now() WHERE revision_id=%s", (rev,))
            self.assertEqual(404, self.client.get(api_url, HTTP_AUTHORIZATION=f"Bearer {tok1}").status_code)

    def test_late_competitor_deletion_allows_commit_while_recovered_candidate_holds(self):
        self.observe("comp-deleted", 1)
        self.observe("comp-recovered", 1, availability="unavailable")
        self.observe("winner", 2)
        job = self.prepare()
        file_win = one("SELECT id FROM faheem_mvp.drive_files WHERE provider_id='winner'")["id"]
        drive = Mock()
        drive.metadata.side_effect = lambda pid: (
            {"version": "1", "trashed": True} if pid == "comp-deleted" else {"version": "1", "trashed": False}
        )
        self.assertFalse(_known_candidates_unchanged(drive, job, file_win))
        self.assertEqual("deleted", one("SELECT availability FROM faheem_mvp.drive_files WHERE provider_id='comp-deleted'")["availability"])
        execute("UPDATE faheem_mvp.drive_files SET availability='deleted' WHERE provider_id='comp-recovered'")
        self.assertTrue(_known_candidates_unchanged(drive, job, file_win))

    def test_u09_register_profile_validates_geometry_components_ocr_blocks_and_dry_run(self):
        import json
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError

        base_schema = {
            "study_year": 1,
            "context": {
                "course": {"text": self.context["course"], "rect": [15, 8, 150, 24]},
                "calendar_year": {"text": self.context["calendar_year"], "rect": [15, 28, 150, 44]},
                "session": {"text": self.context["session"], "rect": [15, 48, 150, 64]},
                "final_column": {"text": self.context["final_column"], "rect": [295, 68, 373, 84]},
            },
            "body": [20, 90, 450, 150],
            "row_height": 30,
            "columns": {"exam_number": [20, 100], "name": [105, 295], "final": [300, 370], "written": [375, 445]},
            "allowed_components": ["written"],
            "absence_labels": ["غائب"],
            "headers": {"exam_number": "الامتحاني", "name": "الاسم", "final": "النهائية"},
        }
        with self.assertRaisesRegex(Exception, "UNSUPPORTED_CORPUS_MODE"):
            register_profile({"profile_id": "u09-ocr", "scope_id": self.scope, "evidence_ref": "u09",
                              "schema": {**base_schema, "ocr": True}})
        with self.assertRaisesRegex(Exception, "PARSER_COMPONENT_NOT_ALLOWED"):
            register_profile({"profile_id": "u09-bad-comp", "scope_id": self.scope, "evidence_ref": "u09",
                              "schema": {**base_schema, "allowed_components": ["lab"]}})
        bad_align = {**base_schema, "columns": {**base_schema["columns"], "final": [400, 445], "written": [375, 395]}}
        with self.assertRaisesRegex(Exception, "PARSER_GEOMETRY_INVALID"):
            register_profile({"profile_id": "u09-misalign", "scope_id": self.scope, "evidence_ref": "u09", "schema": bad_align})

        payload = {"profile_id": "u09-valid-geom", "scope_id": self.scope, "evidence_ref": "u09-approved", "schema": base_schema}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "u09-profile.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            dry_out = StringIO()
            call_command("mvp", "register-profile", str(path), "--dry-run", stdout=dry_out)
            self.assertEqual({"dry_run": True, "profile_id": "u09-valid-geom", "scope_id": self.scope, "layouts": 1, "bound_now": True},
                             json.loads(dry_out.getvalue()))
            self.assertIsNone(one("SELECT id FROM faheem_mvp.parser_profiles WHERE id='u09-valid-geom'"))

            call_command("mvp", "register-profile", str(path), stdout=StringIO())
            self.assertIsNotNone(one("SELECT id FROM faheem_mvp.parser_profiles WHERE id='u09-valid-geom'"))
            path.write_text(json.dumps({**payload, "schema": {**base_schema, "row_height": 15}}), encoding="utf-8")
            with self.assertRaisesMessage(CommandError, "PARSER_PROFILE_IMMUTABLE"):
                call_command("mvp", "register-profile", str(path), stdout=StringIO())

    def test_u11_official_effect_components_filter_and_canonicalize_same_final_changes(self):
        schema_bad = {
            "context": {key: {"text": value} for key, value in self.context.items()},
            "allowed_components": ["written"],
            "official_effect_components": ["lab"],
        }
        with self.assertRaisesRegex(Exception, "PARSER_COMPONENT_NOT_ALLOWED"):
            register_profile({"profile_id": "u11-bad-official", "scope_id": self.scope,
                              "evidence_ref": "u11", "schema": schema_bad})

        self.observe("u11-base", 1)
        cfg = {**settings.MVP_CONFIG, "official_effect_components": ["lab", "written"]}
        with self.settings(MVP_CONFIG=cfg):
            self.assertEqual("published", self.finish(self.prepare(), [
                self.row(1, 75, {"written": 25, "lab": 20, "notes": 5}),
            ]))
        grade = self.grades()[0]
        self.assertEqual(["lab", "written"], list(grade["components"].keys()))
        self.assertEqual({"lab": 20, "written": 25}, grade["components"])

        # Same-final change touching only unapproved auxiliary component produces no new version (Q185).
        self.observe("u11-unapproved", 2)
        noop_job = self.prepare()
        with self.settings(MVP_CONFIG=cfg):
            self.assertEqual("no_change", self.finish(noop_job, [
                self.row(1, 75, {"written": 25, "notes": 99}),
            ]))
        self.assertEqual(1, one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["version"])
        self.assertEqual(1, self.events("MarksPublicationCommitted"))
        noop_ev = one("SELECT disposition,reason_code FROM faheem_mvp.processing_row_evidence WHERE job_id=%s",
                      (noop_job["id"],))
        self.assertEqual(("unchanged", "SAME_FINAL_COMPONENT_UNAPPROVED"), (noop_ev["disposition"], noop_ev["reason_code"]))

        # Same-final change with component_only_updates=False is preserved as disabled no-op reason.
        self.observe("u11-disabled", 3)
        disabled_job = self.prepare()
        with self.settings(MVP_CONFIG={**cfg, "component_only_updates": False}):
            self.assertEqual("no_change", self.finish(disabled_job, [
                self.row(1, 75, {"written": 30}),
            ]))
        disabled_ev = one("SELECT disposition,reason_code FROM faheem_mvp.processing_row_evidence WHERE job_id=%s",
                          (disabled_job["id"],))
        self.assertEqual(("unchanged", "SAME_FINAL_COMPONENT_DISABLED"), (disabled_ev["disposition"], disabled_ev["reason_code"]))

        # Approved component update on same final commits canonical sorted official keys only.
        self.observe("u11-approved", 4)
        updated_job = self.prepare()
        with self.settings(MVP_CONFIG=cfg):
            self.assertEqual("published", self.finish(updated_job, [
                self.row(1, 75, {"written": 30, "notes": 88}),
            ]))
        updated_grade = self.grades()[0]
        self.assertEqual(["lab", "written"], list(updated_grade["components"].keys()))
        self.assertEqual({"lab": 20, "written": 30}, updated_grade["components"])
        updated_ev = one("SELECT disposition,reason_code FROM faheem_mvp.processing_row_evidence WHERE job_id=%s",
                         (updated_job["id"],))
        self.assertEqual(("applied", "SAME_FINAL_COMPONENT_UPDATED"), (updated_ev["disposition"], updated_ev["reason_code"]))

    def test_u11_durable_fallback_evidence_survives_artifact_and_snapshot_expiry(self):
        rev1, _ = self.observe("u11-v1", 1)
        self.assertEqual("published", self.finish(self.prepare(), [
            self.row(1, 75), self.row(2, 80), self.row(3, 90),
        ]))
        self.observe("u11-v2", 2)
        corr_job = self.prepare()
        with TemporaryDirectory() as tmp:
            with override_settings(MVP_PRIVATE_ROOT=Path(tmp)):
                temp_digest = digest("expired-manifest-blob")
                temp_path = artifact_path(corr_job["id"], corr_job["attempt"], temp_digest)
                temp_path.parent.mkdir(parents=True, exist_ok=True)
                temp_path.write_bytes(b"sealed-temp-artifact")
                insert("processing_artifacts", {
                    "job_id": corr_job["id"], "attempt": corr_job["attempt"],
                    "digest": temp_digest, "source_digest": digest("u11-v2"),
                    "schema_version": "1.0", "expires_at": now(),
                })
                self.assertEqual("published", self.finish(corr_job, [
                    self.row(1, 76), self.row(2, None),
                ]))
                self.assertTrue(temp_path.exists())
                operations.run_retention(Mock())
                self.assertFalse(temp_path.exists())
        evidence = operations.export_processing_evidence(corr_job["id"])
        by_key = {row["evidence_key"]: row for row in evidence["durable_evidence"]}
        rec2 = by_key[f"record:{self.records[2]}"]
        rec3 = by_key[f"record:{self.records[3]}"]
        self.assertEqual(("fallback_blank", "ROW_BLANK", rev1, "page:1/row:2", 1), (
            rec2["disposition"], rec2["reason_code"], rec2["retained_revision_id"],
            rec2["retained_row_ref"], rec2["retained_publication_version"],
        ))
        self.assertEqual(("fallback_omitted_or_unmatched", "OMITTED_OR_UNMATCHED", rev1, "page:1/row:3", 1), (
            rec3["disposition"], rec3["reason_code"], rec3["retained_revision_id"],
            rec3["retained_row_ref"], rec3["retained_publication_version"],
        ))
        serialized = encoded(evidence)
        self.assertNotIn("طالب 2", serialized)
        self.assertNotIn("final_mark", serialized)
        self.assertNotIn("academic_record_id", serialized)



@skipUnless(connection.vendor == "postgresql", "Publication row locks require PostgreSQL")
class ConcurrentPublicationTest(PublicationFixture, TransactionTestCase):
    def test_ac_16_two_publishers_share_the_first_scope_lock_and_commit_once(self):
        self.seed()
        self.observe("first", 1)
        job = self.prepare()
        ready = Barrier(3)
        def publish():
            try:
                ready.wait(timeout=10)
                return self.finish(job, [self.row(1, 75)])
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                one("SELECT id FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (self.scope,))
                calls = [pool.submit(publish) for _ in range(2)]
                ready.wait(timeout=10)
            self.assertEqual(["published", "published"], [call.result(timeout=10) for call in calls])
        self.assertEqual(1, self.events("MarksPublicationCommitted"))
        self.assertEqual(75, self.grades()[0]["final_mark"])
        self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.publication_versions WHERE scope_id=%s", (self.scope,))["total"])
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "checkpoint_key": "synthetic-checkpoint-key-for-u11-test"}):
            cp12 = operations.checkpoint()
            self.assertEqual(12, cp12["version"])
            self.assertTrue(operations.verify_checkpoint(cp12))
            execute("UPDATE faheem_mvp.processing_row_evidence SET reason_code='U11_TAMPERED' WHERE job_id=%s", (job["id"],))
            self.assertFalse(operations.verify_checkpoint(cp12))
        execute("TRUNCATE faheem_mvp.academic_years, faheem_mvp.courses, faheem_mvp.parser_profiles, faheem_mvp.academic_records, faheem_mvp.outbox_events CASCADE")
