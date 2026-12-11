import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TransactionTestCase

from .. import academic, admin_access, content, identity, operations, pilot, recovery, reference
from ..publication import emit, invalidate
from ..support import Rejected, digest, encoded, execute, insert, one, query
from .test_publication import PublicationFixture


@skipUnless(connection.vendor == "postgresql", "Recovery needs PostgreSQL snapshot isolation")
class RestorePreparationTest(PublicationFixture, TransactionTestCase):
    def tearDown(self):
        execute("""
            TRUNCATE faheem_mvp.academic_years, faheem_mvp.courses, faheem_mvp.parser_profiles,
                     faheem_mvp.academic_records, faheem_mvp.outbox_events, faheem_mvp.student_accounts,
                     faheem_mvp.password_reset_requests, faheem_mvp.telegram_admins, faheem_mvp.recovery_approvers CASCADE
        """)
        super().tearDown()

    def test_checkpoint_covers_catalogue_content_and_recovery_approval_changes(self):
        self.seed()
        course = one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["course_id"]
        material = insert("educational_materials", {"id": uuid4(), "course_id": course, "provider_id": "synthetic-material",
                          "source_class": "contribution", "category": "summary", "title": "Synthetic teaching material",
                          "search_title": "synthetic teaching material", "rights_ref": "test-rights", "attribution": "Test faculty",
                          "digest": digest("synthetic material"), "byte_size": 18}, returning="id")
        execute("INSERT INTO faheem_mvp.telegram_admins (telegram_id,role,scopes) VALUES (90,'super_admin','[]')")
        admin_access.set_recovery_approver(90, 91, True, "synthetic-approver")
        admin_access.set_recovery_approver(90, 92, True, "synthetic-approver")
        request = admin_access.start_recovery(91, 90, 93, "synthetic-recovery")
        flags = {**settings.MVP_CONFIG, "guide_generation": True, "checkpoint_key": "synthetic-checkpoint-key-for-recovery-test"}

        with self.settings(MVP_CONFIG=flags):
            legacy = operations.checkpoint(7)
            before = operations.checkpoint()
            insert("course_aliases", {"course_id": course, "normalized_alias": "synthetic added alias"})
            self.assertFalse(operations.verify_checkpoint(before))
            before = operations.checkpoint()
            content.approve_excerpt(material, 90, "synthetic-approval", "An approved synthetic study excerpt.")
            self.assertFalse(operations.verify_checkpoint(before))
            before = operations.checkpoint()
            self.assertEqual("waiting", admin_access.approve_recovery(91, request))
            self.assertFalse(operations.verify_checkpoint(before))
            self.assertTrue(operations.verify_checkpoint(legacy))
            self.assertTrue(operations.verify_checkpoint(operations.checkpoint()))

    def test_restore_verifies_latest_pending_faculty_teaching_snapshot(self):
        self.seed()
        course = one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["course_id"]
        execute("""
            INSERT INTO faheem_mvp.faculty_roots (id,academic_year_id,evidence_ref,approved_at)
            VALUES ('synthetic-teaching',%s,'synthetic-root',now())
        """, (self.year,))
        insert("teaching_roots", {"root_id": "synthetic-teaching", "course_id": course,
                                  "category": "lecture", "rights_ref": "synthetic-rights"})
        file = insert("drive_files", {"root_id": "synthetic-teaching", "provider_id": "synthetic-teaching-pdf",
                      "parent_id": "synthetic-teaching", "name": "Synthetic lecture.pdf", "availability": "unavailable"},
                      returning="id")
        body = b"%PDF-1.7 synthetic Faculty teaching fixture"
        for version in (1, 2):
            snapshot = str(uuid4())
            revision = insert("source_revisions", {"file_id": file, "snapshot_ref": snapshot,
                              "digest": digest(body + bytes([version])), "byte_size": len(body) + 1}, returning="id")
            observation = insert("source_metadata_observations", {"file_id": file, "revision_id": revision,
                                  "provider_version": version, "created_at": "2025-04-01",
                                  "modified_at": "2025-04-01", "discovery_order": revision}, returning="id")
            insert("faculty_material_jobs", {"observation_id": observation, "state": "running" if version == 1 else "queued"})

        flags = {**settings.MVP_CONFIG, "recovery_hold": True, "checkpoint_key": "synthetic-checkpoint-key-for-recovery-test"}
        with TemporaryDirectory() as root, self.settings(MVP_PRIVATE_ROOT=Path(root), MVP_CONFIG=flags):
            current = operations.checkpoint()
            queue = Mock(llen=Mock(return_value=0))
            with self.assertRaisesMessage(Rejected, "RESTORE_CHECKPOINT_MISMATCH"):
                recovery.prepare_restore(operations.checkpoint(7), drive=Mock(), queue=queue)
            with self.assertRaisesMessage(Rejected, "RESTORE_REQUIRED_SNAPSHOT_MISMATCH"):
                recovery.prepare_restore(current, drive=Mock(), queue=queue)
            snapshots = Path(root, "snapshots")
            snapshots.mkdir()
            path = snapshots / f"{snapshot}.pdf"
            path.write_bytes(body + b"\x01")
            with self.assertRaisesMessage(Rejected, "RESTORE_REQUIRED_SNAPSHOT_MISMATCH"):
                recovery.prepare_restore(current, drive=Mock(), queue=queue)
            path.write_bytes(body + b"\x02")
            restored = recovery.prepare_restore(current, drive=Mock(), queue=queue)
            self.assertEqual(1, restored["private_snapshots"])
            self.assertTrue(restored["recovery_hold"])

    def test_current_checkpoint_detects_loss_of_enrollment_snapshot_evidence(self):
        self.seed()
        flags = {**settings.MVP_CONFIG, "checkpoint_key": "synthetic-checkpoint-key-for-recovery-test"}
        with self.settings(MVP_CONFIG=flags):
            previous = operations.checkpoint()
            legacy = operations.checkpoint(4)
            empty = {"source_ref": "authorized-empty-fixture", "assessments": [
                {"scope_id": self.scope, "snapshot_version": 1, "exam_numbers": []},
            ]}
            self.assertEqual(0, reference.import_enrollments(empty, digest("empty-fixture")))
            self.assertTrue(operations.verify_checkpoint(legacy))
            self.assertFalse(operations.verify_checkpoint(previous))
            after = operations.checkpoint()
            self.assertTrue(operations.verify_checkpoint(after))
            execute("DELETE FROM faheem_mvp.assessment_enrollment_snapshots WHERE scope_id=%s", (self.scope,))
            self.assertFalse(operations.verify_checkpoint(after))

    def test_outbox_refresh_resumes_after_an_interrupted_batch(self):
        self.seed()
        self.observe("evaluation-batches", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(number, 70) for number in self.records]))
        event = one("SELECT id FROM faheem_mvp.outbox_events WHERE type='MarksPublicationCommitted'")["id"]
        emit("AdministrativeNotificationRequired", "other-effect", {"code": "STUDENT_REGISTERED"})
        flags = {**settings.MVP_CONFIG, "checkpoint_key": "synthetic-checkpoint-key-for-recovery-test"}

        def fresh_records():
            return [row["academic_record_id"] for row in query("""
                SELECT academic_record_id FROM faheem_mvp.derived_academic_states
                WHERE computed_revision=input_revision ORDER BY academic_record_id
            """)]

        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.operations._EVALUATION_BATCH_SIZE", 2):
            self.assertTrue(operations._deliver_event())
            self.assertEqual([self.records[1], self.records[2]], fresh_records())
            partial = operations.operation_status(event)
            self.assertEqual(2, partial["evaluation_records_processed"])
            self.assertIsNone(partial["delivered_at"])
            self.assertIsNone(one("SELECT 1 FROM faheem_mvp.consumer_receipts WHERE event_id=%s", (event,)))
            self.assertTrue(operations._deliver_event())
            self.assertIsNotNone(one("SELECT delivered_at FROM faheem_mvp.outbox_events WHERE effect_key='other-effect'")["delivered_at"])

            current = operations.checkpoint()
            legacy = operations.checkpoint(6)
            execute("UPDATE faheem_mvp.outbox_events SET evaluation_offset=1 WHERE id=%s", (event,))
            self.assertFalse(operations.verify_checkpoint(current))
            self.assertTrue(operations.verify_checkpoint(legacy))
            execute("UPDATE faheem_mvp.outbox_events SET evaluation_offset=2 WHERE id=%s", (event,))

            def interrupt(records, *, limit):
                academic.refresh_evaluations(records, limit=limit)
                self.assertEqual([self.records[1], self.records[2], self.records[3], self.records[4]], fresh_records())
                raise KeyboardInterrupt

            with patch("apps.mvp.operations.refresh_evaluations", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
                operations._deliver_event()
            self.assertEqual([self.records[1], self.records[2]], fresh_records())
            self.assertTrue(operations.verify_checkpoint(current))

            with patch("apps.mvp.academic._evaluate_record", wraps=academic._evaluate_record) as evaluate:
                operations.dispatch_events()
                operations.dispatch_events()
            self.assertEqual([self.records[3], self.records[4], self.records[5]],
                             [call.args[0]["academic_record_id"] for call in evaluate.call_args_list])
            self.assertEqual(sorted(self.records.values()), fresh_records())
            self.assertEqual([{"consumer": "academic_evaluation"}], query(
                "SELECT consumer FROM faheem_mvp.consumer_receipts WHERE event_id=%s", (event,)))
            self.assertIsNotNone(operations.operation_status(event)["delivered_at"])
            self.assertEqual(1, self.events("MarksPublicationCommitted"))

    def test_overlapping_outbox_events_refresh_each_stale_revision_once(self):
        self.seed()
        self.observe("overlapping-evaluation-events", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(number, 78) for number in self.records]))
        overlap = [self.records[1], self.records[2], self.records[3]]
        emit("YearEndEvidenceUpdated", "overlapping-evaluation", {"record_ids": overlap})
        with patch("apps.mvp.operations._EVALUATION_BATCH_SIZE", 2), patch(
            "apps.mvp.academic._evaluate_record", wraps=academic._evaluate_record
        ) as evaluate:
            operations.dispatch_events()
            self.assertEqual(sorted(self.records.values()), sorted(
                call.args[0]["academic_record_id"] for call in evaluate.call_args_list))
            counts = query("""
                SELECT effect_key,evaluation_offset FROM faheem_mvp.outbox_events
                WHERE delivered_at IS NOT NULL ORDER BY effect_key
            """)
            self.assertEqual([3, 5], [row["evaluation_offset"] for row in counts])
            self.assertEqual(2, one("SELECT count(*) AS n FROM faheem_mvp.consumer_receipts")["n"])

            evaluate.reset_mock()
            record = self.records[2]
            invalidate(record)
            emit("YearEndEvidenceUpdated", "later-evaluation", {"record_ids": overlap})
            operations.dispatch_events()
            self.assertEqual([record], [call.args[0]["academic_record_id"] for call in evaluate.call_args_list])
            projection = one("""
                SELECT computed_revision,input_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s
            """, (record,))
            self.assertEqual(projection["input_revision"], projection["computed_revision"])

    def test_outbox_checkpoint_skips_already_current_records(self):
        self.seed()
        self.observe("sparse-evaluation-event", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(number, 70) for number in self.records]))
        event = one("SELECT id FROM faheem_mvp.outbox_events WHERE type='MarksPublicationCommitted'")["id"]
        records = sorted(self.records.values())
        academic.refresh_evaluations([records[0], records[2], records[3]])

        with patch("apps.mvp.operations._EVALUATION_BATCH_SIZE", 1), patch(
            "apps.mvp.academic._evaluate_record", wraps=academic._evaluate_record
        ) as evaluate:
            self.assertTrue(operations._deliver_event())
            partial = operations.operation_status(event)
            self.assertEqual(2, partial["evaluation_records_processed"])
            self.assertIsNone(partial["delivered_at"])
            self.assertTrue(operations._deliver_event())
            complete = operations.operation_status(event)
            self.assertEqual(len(records), complete["evaluation_records_processed"])
            self.assertIsNotNone(complete["delivered_at"])
            self.assertEqual([records[1], records[4]],
                             [call.args[0]["academic_record_id"] for call in evaluate.call_args_list])

    def test_pilot_cli_checks_publication_job_and_current_faculty_identity(self):
        self.seed()
        self.observe("pilot-initial", 1)
        first = self.prepare()
        self.assertEqual("published", self.finish(first, [self.row(1, 74)]))
        self.observe("pilot-correction", 2)
        correction = self.prepare()
        self.assertEqual("published", self.finish(correction, [self.row(1, 80)]))
        expected = {"scope_id": self.scope, "publication_version": 2, "accepted_source_digest": digest("pilot-correction"),
                    "evidence_ref": "synthetic-pilot-check", "job": correction["id"], "job_state": "published",
                    "dispositions": {"applied": 1}, "grades": [{"exam_number": "1", "final_mark": 80,
                    "missing_reason": None, "source_digest": digest("pilot-correction")}]}

        def compare(path, matches):
            path.write_text(encoded(expected), encoding="utf-8")
            output = StringIO()
            if matches:
                call_command("mvp", "pilot-verify", str(path), stdout=output)
            else:
                with self.assertRaises(CommandError):
                    call_command("mvp", "pilot-verify", str(path), stdout=output)
            self.assertNotIn("exam_number", output.getvalue())
            self.assertNotIn("final_mark", output.getvalue())
            result = json.loads(output.getvalue())
            self.assertEqual(matches, result["matched"])
            return result["checks"]

        with TemporaryDirectory() as root:
            path = Path(root) / "expected.json"
            self.assertTrue(compare(path, True)["job_publication_matches"])
            expected["job"] = first["id"]
            mismatched = compare(path, False)
            self.assertTrue(mismatched["job_state_matches"])
            self.assertFalse(mismatched["job_publication_matches"])
            expected["job"] = correction["id"]
            execute("UPDATE faheem_mvp.academic_records SET replaced_by=%s WHERE id=%s", (self.records[2], self.records[1]))
            self.assertEqual(1, compare(path, False)["unexpected_rows"])

    def test_restore_checks_latest_deliveries_rebuilds_projection_and_revokes_old_credentials(self):
        self.seed()
        retired, _ = self.observe("restore-tombstone", 1)
        revision, _ = self.observe("restore-fixture", 2)
        body = b"%PDF-1.7 synthetic recovery fixture"
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s WHERE id=%s",
                (digest(body), len(body), revision))
        snapshot = one("SELECT snapshot_ref FROM faheem_mvp.source_revisions WHERE id=%s", (revision,))["snapshot_ref"]
        job = self.prepare()
        self.assertEqual("published", self.finish(job, [self.row(1, 74)]))
        expected = {"scope_id": self.scope, "publication_version": 1, "accepted_source_digest": digest(body),
                    "evidence_ref": "fixture-pilot", "job": job["id"], "job_state": "published", "dispositions": {"applied": 1},
                    "grades": [{"exam_number": "1", "final_mark": 74, "missing_reason": None, "source_digest": digest(body)}]}
        self.assertTrue(pilot.verify_publication(expected)["matched"])
        expected["grades"][0]["final_mark"] = 73
        comparison = pilot.verify_publication(expected)
        self.assertFalse(comparison["matched"])
        self.assertEqual(1, comparison["checks"]["mismatched_rows"])
        tombstone = one("""
            UPDATE faheem_mvp.source_revisions SET snapshot_deleted_at=now() WHERE id=%s RETURNING snapshot_ref
        """, (retired,))["snapshot_ref"]
        execute("UPDATE faheem_mvp.managed_copies SET deletion_verified_at=now() WHERE revision_id=%s", (retired,))
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        session = identity._new_session(account)
        binding_code = identity.challenge("bind", account)
        notification = insert("student_reports", {"id": uuid4(), "account_id": account, "scope_id": self.scope,
                              "target_chat": 8888, "state": "sending", "attempts": 1}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 8888})
        identity.queue_recovery("0912345678")
        with self.assertRaises(KeyboardInterrupt):
            identity.dispatch_recovery(Mock(side_effect=KeyboardInterrupt))
        reset = one("SELECT request_id,state FROM faheem_mvp.password_reset_deliveries")
        self.assertEqual("sending", reset["state"])
        identity.queue_recovery("0912345678")
        flags = {**settings.MVP_CONFIG, "checkpoint_key": "synthetic-checkpoint-key-for-recovery-test",
                 "recovery_hold": True, "academic_claims": True}
        drive = Mock()
        drive.verified_copy.return_value = True
        queue = Mock()
        queue.llen.return_value = 0
        with TemporaryDirectory() as root, self.settings(MVP_PRIVATE_ROOT=Path(root), MVP_CONFIG=flags):
            claim_code = identity.invite_claim(90, account, self.records[1], "synthetic-invitation")
            execute("""
                INSERT INTO faheem_mvp.claim_candidates (digest,account_id,record_id,expires_at)
                VALUES (%s,%s,%s,now()+interval '30 minutes')
            """, (digest("synthetic-candidate"), account, self.records[1]))
            legacy = operations.checkpoint(5)
            old_delivery = operations.checkpoint()
            execute("UPDATE faheem_mvp.password_reset_deliveries SET updated_at=now() WHERE request_id=%s", (reset["request_id"],))
            self.assertTrue(operations.verify_checkpoint(legacy))
            self.assertFalse(operations.verify_checkpoint(old_delivery))
            older = operations.checkpoint()
            execute("UPDATE faheem_mvp.student_reports SET attempts=2 WHERE id=%s", (notification,))
            with self.assertRaisesMessage(Rejected, "RESTORE_CHECKPOINT_MISMATCH"):
                recovery.prepare_restore(older, drive=drive, queue=queue)
            current = operations.checkpoint()
            with self.assertRaisesMessage(Rejected, "RESTORE_REQUIRED_SNAPSHOT_MISMATCH"):
                recovery.prepare_restore(current, drive=drive, queue=queue)
            snapshots = Path(root, "snapshots")
            snapshots.mkdir()
            (snapshots / f"{snapshot}.pdf").write_bytes(body)
            resurrected = snapshots / f"{tombstone}.pdf"
            resurrected.write_bytes(b"synthetic stale snapshot")
            queue.llen.return_value = 1
            with self.assertRaisesMessage(Rejected, "RESTORE_QUEUE_NOT_EMPTY"):
                recovery.prepare_restore(current, drive=drive, queue=queue)
            queue.llen.return_value = 0
            drive.managed_copy_absent.return_value = False
            with self.assertRaisesMessage(Rejected, "RESTORE_DELETED_COPY_PRESENT_OR_UNVERIFIED"):
                recovery.prepare_restore(current, drive=drive, queue=queue)
            self.assertTrue(resurrected.exists())
            drive.managed_copy_absent.return_value = True
            result = recovery.prepare_restore(current, drive=drive, queue=queue)
            self.assertTrue(result["recovery_hold"])
            self.assertEqual(1, result["projections_rebuilt"])
            self.assertEqual(2, result["interrupted_deliveries_marked_unknown"])
            self.assertEqual(1, result["queued_reset_requests_discarded"])
            self.assertEqual(1, result["deleted_copies_verified_absent"])
            self.assertEqual(1, result["restored_tombstones_purged"])
            self.assertEqual(2, result["restored_claim_codes_revoked"])
            with self.assertRaises(Rejected):
                identity.request_claim(account, claim_code)
            self.assertIsNotNone(one("SELECT consumed_at FROM faheem_mvp.claim_candidates WHERE digest=%s",
                                     (digest("synthetic-candidate"),))["consumed_at"])
            self.assertFalse(resurrected.exists())
            self.assertTrue(operations.verify_checkpoint(result["post_recovery_checkpoint"]))
            self.assertFalse(operations.verify_checkpoint(current))
            self.assertEqual(503, self.client.get("/api/v1/health/ready").status_code)
        self.assertEqual(74, self.grades()[0]["final_mark"])
        self.assertEqual("unknown", one("SELECT state FROM faheem_mvp.student_reports WHERE id=%s", (notification,))["state"])
        self.assertEqual({"state": "unknown", "usable": False}, identity.telegram_recovery_status(8888))
        sender = Mock()
        identity.dispatch_recovery(sender)
        sender.assert_not_called()
        with self.assertRaises(Rejected):
            identity.authenticate(session)
        with self.assertRaises(Rejected):
            identity.bind(8888, binding_code)
