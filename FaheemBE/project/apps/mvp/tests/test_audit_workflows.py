import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.test import TestCase
from django.utils.timezone import now
from httpx import ConnectError
from redis import ConnectionError as RedisConnectionError

from .. import academic, content, identity, identity_repair, operations, reference, reports, storage
from ..management.commands.mvp import poll_telegram, run_periodic
from ..publication import emit
from ..support import Rejected, arabic_key, digest, execute, insert, json_value, one, query
from ..telegram import accept_update, callback_token, command, handle_one
from .test_publication import PublicationFixture


@skipUnless(connection.vendor == "postgresql", "Audit workflows require PostgreSQL")
class AuditWorkflowTest(PublicationFixture, TestCase):
    def setUp(self):
        self.seed()
        self.course = one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["course_id"]
        insert("telegram_admins", {"telegram_id": 42, "role": "super_admin", "scopes": json_value([])})
        self.account = self.student("0912345678")

    @staticmethod
    def student(phone):
        return insert("student_accounts", {"phone": phone, "display_name": "طالب تجريبي", "password_hash": "unused",
                                           "phone_evidence_ref": "test-proof"}, returning="id")

    def test_annual_identity_collision_requires_evidence_and_equivalent_marks(self):
        source, canonical = self.records[1], self.records[2]
        self.observe("identity-collision", 1)
        self.finish(self.prepare(), [self.row(1, 70), self.row(2, 75)])
        flags = {**settings.MVP_CONFIG, "academic_claims": True}
        with self.settings(MVP_CONFIG=flags):
            operation = f"/reconcile_annual {source} {canonical} {self.year} 1 faculty-roster-review"
            with self.assertRaisesMessage(Rejected, "OFFICIAL_MARK_CONFLICT_REQUIRES_SOURCE_REVIEW"):
                command(42, operation)
            self.assertEqual(2, len(self.grades()))
            self.observe("identity-collision-correction", 2)
            self.finish(self.prepare(), [self.row(1, 75), self.row(2, 75)])
            command(42, operation)
            identity_row = one("""
                SELECT exam_number FROM faheem_mvp.yearly_exam_identities
                WHERE academic_record_id=%s AND academic_year_id=%s
            """, (canonical, self.year))
            self.assertEqual("1", identity_row["exam_number"])
            self.assertEqual([(canonical, 75)], [(row["academic_record_id"], row["final_mark"]) for row in self.grades()])
            self.assertEqual("2", one("SELECT exam_number FROM faheem_mvp.retired_yearly_exam_identities")["exam_number"])
            command(42, f"/merge_records {source} {canonical} faculty-roster-review")
            self.assertEqual(canonical, one("SELECT replaced_by FROM faheem_mvp.academic_records WHERE id=%s", (source,))["replaced_by"])

    def test_unknown_row_corroboration_checks_origin_and_publishes_new_identity_atomically(self):
        pdf_digest = digest("unknown-marks")
        rev, _ = self.observe("unknown-marks", 1)
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s WHERE id=%s", (pdf_digest, rev))
        first_job = self.prepare()
        rows = [self.row(1, 84), {"exam_number": "77", "raw_name": "طالب مستجد", "row_ref": "page:1/row:2",
                                    "mark": 92, "state": "valid", "components": {}}]
        self.assertEqual("published", self.finish(first_job, rows))
        self.assertEqual(1, len(self.grades()))
        new_student_ref = "page:1/row:2"
        conflicting_origin = digest("existing-roster-origin")
        execute("UPDATE faheem_mvp.yearly_exam_identities SET evidence_origin=%s WHERE academic_year_id=%s AND exam_number='1'",
                (conflicting_origin, self.year))

        cfg = {**settings.MVP_CONFIG, "academic_claims": True, "official_ingestion": True}
        with self.settings(MVP_CONFIG=cfg):
            reviews = command(42, f"/row_reviews {first_job['id']}")
            self.assertIn("unknown_exam_number", reviews)
            with self.assertRaises(Rejected):
                command(43, f"/row_identity {first_job['id']} {new_student_ref} 77 U-077 card-proof {digest('card')} | طالب مستجد")
            # Marks PDF itself cannot corroborate its own unknown student row.
            with self.assertRaisesMessage(Rejected, "CORROBORATION_ORIGIN_NOT_INDEPENDENT"):
                command(42, f"/row_identity {first_job['id']} {new_student_ref} 77 U-077 card-proof {pdf_digest} | طالب مستجد")
            # Shared origin of a conflicting roster identity cannot corroborate a contested row.
            execute("""
                INSERT INTO faheem_mvp.processing_row_evidence (job_id,attempt,evidence_key,row_ref,disposition)
                VALUES (%s,%s,'page:1/row:3','page:1/row:3','identity_mismatch')
            """, (first_job["id"], first_job["attempt"]))
            with self.assertRaisesMessage(Rejected, "CORROBORATION_ORIGIN_NOT_INDEPENDENT"):
                identity_repair.stage_identity_intent(
                    42, first_job["id"], "page:1/row:3", "1", "U-001-ALT", "طالب مختلف", "card-proof", conflicting_origin,
                )

            card_origin = digest("verified-faculty-student-card-077")
            reply = command(42, f"/row_identity {first_job['id']} {new_student_ref} 77 U-077 card-proof-77 {card_origin} | طالب مستجد")
            self.assertIn("الهوية الرسمية", reply)
            # Staging alone creates no permanent record or annual identity yet.
            self.assertIsNone(one("SELECT id FROM faheem_mvp.academic_records WHERE university_id='U-077'"))

            # A blocked publication rolls back the atomic savepoint without leaving created records behind.
            second_job_id = operations.reextract(42, first_job["id"], "retry-with-identity-77")
            blocked_job = one("SELECT * FROM faheem_mvp.processing_jobs WHERE id=%s", (second_job_id,))
            self.assertEqual("blocked", self.finish(blocked_job, rows, context=False))
            self.assertIsNone(one("SELECT id FROM faheem_mvp.academic_records WHERE university_id='U-077'"))

            # Successful re-extraction creates record, annual identity (with origin), consumes intent, and commits grade atomically.
            operations.reextract(42, second_job_id, "retry-after-blocked")
            third_job = self.prepare()
            self.assertEqual("published", self.finish(third_job, rows))
            created = one("SELECT id FROM faheem_mvp.academic_records WHERE university_id='U-077'")
            self.assertIsNotNone(created)
            annual = one("SELECT evidence_origin,academic_record_id FROM faheem_mvp.yearly_exam_identities WHERE academic_year_id=%s AND exam_number='77'",
                         (self.year,))
            self.assertEqual((card_origin, created["id"]), (annual["evidence_origin"], annual["academic_record_id"]))
            grade = one("SELECT final_mark FROM faheem_mvp.current_grades WHERE scope_id=%s AND academic_record_id=%s",
                        (self.scope, created["id"]))
            self.assertEqual(92, grade["final_mark"])
            consumed = one("SELECT consumed_at,academic_record_id FROM faheem_mvp.official_identity_intents WHERE row_ref=%s",
                           (new_student_ref,))
            self.assertIsNotNone(consumed["consumed_at"])
            self.assertEqual(created["id"], consumed["academic_record_id"])

    def test_scoped_guide_uses_approved_syllabus_sources_and_respects_the_study_budget(self):
        insert("telegram_bindings", {"account_id": self.account, "telegram_id": 45})
        flags = {**settings.MVP_CONFIG, "content_reads": True, "guide_generation": True, "guide_token": "fixture",
                 "guide_model_approval": "fixture", "guide_model_version": "fixture-v1"}
        checksum = digest("syllabus-fixture")
        quote = "تعرّف على أساسيات البرمجة في الفصل الأول."
        sources = []
        with self.settings(MVP_CONFIG=flags):
            for index in range(2):
                material = insert("educational_materials", {"id": uuid4(), "course_id": self.course,
                    "academic_year_id": self.year, "provider_id": f"guide-fixture-{index}", "source_class": "contribution",
                    "category": "summary", "title": f"مادة {index}", "search_title": f"مادة {index}", "rights_ref": "fixture",
                    "attribution": "fixture", "digest": checksum, "byte_size": 5}, returning="id")
                content.approve_excerpt(material, 42, "fixture-excerpt", quote)
                sources.append(material)
            content.manage_guide_source(42, sources[0], self.scope, "fixture-syllabus", section="أساسيات البرمجة")
            self.assertIn(str(self.scope), command(45, f"/guide_exams {self.course}"))
            guide_id = command(45, f"/guide {self.course} scope={self.scope} minutes=21 البرمجة").split()[-1]
            reply = Mock(is_success=True)
            reply.json.return_value = {"model_version": "fixture-v1",
                "items": [{"source_id": sources[0], "digest": checksum, "quote": quote}],
                "steps": [{"action": "recall", "evidence": 0}, {"action": "check", "evidence": 0}]}
            with patch("apps.mvp.content.request_json", return_value=reply) as remote:
                content.process_guide(guide_id)
            self.assertEqual([sources[0]], [source["id"] for source in remote.call_args.args[3]["sources"]])
            result = content.guide_detail(self.account, guide_id)
            self.assertEqual(self.scope, result["assessment"]["scope_id"])
            self.assertEqual("أساسيات البرمجة", result["sources"][0]["syllabus_section"])
            self.assertEqual([11, 10], [step["minutes"] for step in result["plan"]["steps"]])
            content.manage_guide_source(42, sources[0], self.scope, "fixture-withdrawal")
            self.assertEqual("source_only", content.guide_detail(self.account, guide_id)["state"])
            self.assertEqual([], content.guide_detail(self.account, guide_id)["sources"])

    def test_guide_outages_show_sources_without_changing_published_results(self):
        self.observe("guide-isolation-marks", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 78)]))
        insert("academic_account_links", {"account_id": self.account, "academic_record_id": self.records[1],
                                          "evidence_ref": "synthetic"})
        insert("telegram_bindings", {"account_id": self.account, "telegram_id": 45})
        token = identity._new_session(self.account)
        session = self.client.session
        session["student_token"] = token
        session.save()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        title, quote = "مصدر البرمجة", "تعرّف على أساسيات البرمجة في الفصل الأول."
        checksum = digest("guide-outage-source")
        material = insert("educational_materials", {"id": uuid4(), "course_id": self.course,
            "academic_year_id": self.year, "provider_id": "guide-outage-fixture", "source_class": "contribution",
            "category": "summary", "title": title, "search_title": title, "rights_ref": "fixture",
            "attribution": "fixture", "digest": checksum, "byte_size": 5}, returning="id")
        flags = {**settings.MVP_CONFIG, "content_reads": True, "academic_reads": True, "guide_generation": True,
                 "guide_token": "synthetic-guide"}
        with self.settings(MVP_CONFIG=flags):
            content.approve_excerpt(material, 42, "fixture-excerpt", quote)
            result_path = "/api/v1/student/results"
            published = self.client.get(result_path, **auth).json()["attempts"]
            self.assertEqual([78], [row["final_mark"] for row in published])

            queued = content.request_guide(self.account, self.course, "البرمجة")
            self.assertEqual("queued", content.guide_detail(self.account, queued)["state"])
            execute("UPDATE faheem_mvp.guide_requests SET requested_at=now()-interval '3 minutes' WHERE id=%s", (queued,))
            fallback = self.client.get(f"/api/v1/guides/{queued}", **auth).json()
            self.assertEqual("source_only", fallback["state"])
            self.assertIsNone(fallback["guide"])
            self.assertEqual([material], [source["id"] for source in fallback["sources"]])
            self.assertContains(self.client.get(f"/guide/{queued}"), "يمكنك الرجوع إلى المصادر")
            self.assertIn(title, command(45, f"/guide_status {queued}"))
            self.assertNotIn("قيد الإعداد", command(45, f"/guide_status {queued}"))
            with patch("apps.mvp.content.request_json") as remote:
                content.process_guide(queued)
                remote.assert_not_called()
            with patch("apps.mvp.operations.queue_connection", side_effect=RedisConnectionError), patch(
                "apps.mvp.management.commands.mvp.close_old_connections"
            ), patch("apps.mvp.management.commands.mvp.connections.close_all"):
                run_periodic("guides", 60)
            self.assertEqual("GUIDE_QUEUE_EXPIRED", operations.operation_status(queued)["failure_code"])

            offline = content.request_guide(self.account, self.course, "البرمجة")
            with patch("apps.mvp.content.request_json", side_effect=ConnectError("synthetic offline service")):
                content.process_guide(offline)
            self.assertEqual("source_only", content.guide_detail(self.account, offline)["state"])

            late = content.request_guide(self.account, self.course, "البرمجة")

            def late_response(*args, **kwargs):
                execute("UPDATE faheem_mvp.guide_requests SET dispatched_at=now()-interval '3 minutes' WHERE id=%s", (late,))
                return Mock(is_success=True, json=Mock(return_value={"model_version": "synthetic-v1", "items": [
                    {"source_id": material, "digest": checksum, "quote": quote},
                ]}))

            with patch("apps.mvp.content.request_json", side_effect=late_response):
                content.process_guide(late)
            self.assertEqual("GUIDE_DISPATCH_EXPIRED", operations.operation_status(late)["failure_code"])
            self.assertIsNone(content.guide_detail(self.account, late)["guide"])
            self.assertEqual(published, self.client.get(result_path, **auth).json()["attempts"])

    def test_scoped_admin_can_stage_and_preview_policy_without_activating_it(self):
        policy = {"version": "fixture-policy-review", "first_year": 2025, "last_year": 2025, "authority_ref": "fixture-decree",
                  "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                            "promotion_limit": 4, "assistance": []}}
        stage = "/stage_policy " + json.dumps(policy)
        with self.assertRaises(Rejected):
            command(43, stage)
        draft = command(42, stage).split()[-1]
        self.assertEqual(draft, command(42, stage).split()[-1])
        preview = json.loads(command(42, f"/policy {draft}"))
        self.assertEqual(5, preview["official_records"])
        self.assertIn("pass_mark", preview["changed_rules"])
        self.assertIsNone(preview["activated_at"])
        self.assertIn(draft, command(42, "/policies"))
        policy["rules"]["pass_mark"] = 65
        with self.assertRaisesMessage(Rejected, "POLICY_DRAFT_CONFLICT"):
            command(42, "/stage_policy " + json.dumps(policy))

    def test_operator_evidence_export_omits_grade_values_and_row_identities(self):
        self.observe("export-fixture", 1)
        job = self.prepare()
        self.finish(job, [self.row(1, 73), self.row(101, 72)])
        with self.assertRaises(Rejected):
            command(43, f"/operation_evidence {job['id']}")
        accept_update({"update_id": 121, "message": {"from": {"id": 42, "is_bot": False},
                       "chat": {"id": 42, "type": "private"}, "text": f"/operation_evidence {job['id']}"}})
        telegram = Mock()
        telegram.document.return_value = "sent"
        self.assertTrue(handle_one(telegram))
        chat, body = telegram.document.call_args.args
        self.assertEqual(42, chat)
        self.assertEqual("application/json", telegram.document.call_args.kwargs["media_type"])
        evidence = json.loads(body)
        self.assertEqual({"applied", "unknown_exam_number"}, {row["disposition"] for row in evidence["row_dispositions"]})
        self.assertNotIn(b"final_mark", body)
        self.assertNotIn(b"academic_record_id", body)
        self.assertIn("processing_evidence_exported", command(42, "/audit"))

    def test_exact_candidate_is_redacted_account_bound_and_needs_staff_approval(self):
        record = self.records[1]
        execute("""
            UPDATE faheem_mvp.academic_records SET university_id='SYNTH-123',official_name='طالب تجريبي',normalized_name='طالب تجريبي'
            WHERE id=%s
        """, (record,))
        config = {**settings.MVP_CONFIG, "academic_claims": True, "claim_candidate_approval": "synthetic-privacy-review"}
        with self.settings(MVP_CONFIG=config):
            candidates = identity.claim_candidates(self.account, 2025, "SYNTH-123")
            self.assertEqual([{"official_name", "academic_year", "department", "candidate"}], [set(row) for row in candidates])
            other = self.student("0912345679")
            with self.assertRaises(Rejected):
                identity.select_candidate(other, candidates[0]["candidate"])
            request = identity.select_candidate(self.account, candidates[0]["candidate"])
            self.assertFalse(one("SELECT 1 FROM faheem_mvp.academic_account_links WHERE account_id=%s", (self.account,)))
            identity.approve_claim(request, 42, "test-confirmed")
            self.assertEqual(record, one("SELECT academic_record_id FROM faheem_mvp.academic_account_links")["academic_record_id"])

    def test_claim_candidate_limit_enforces_configured_boundary_14_15_16(self):
        applicant = insert("student_accounts", {"phone": "0912345690", "display_name": "طالب تجريبي عام",
                                                "password_hash": "unused", "phone_evidence_ref": "test-proof"},
                           returning="id")

        def add_record(idx):
            name = f"طالب تجريبي عام {idx:02d}"
            rec = insert("academic_records", {"official_name": name, "normalized_name": arabic_key(name),
                                              "provenance": "faculty"}, returning="id")
            insert("yearly_exam_identities", {"academic_year_id": self.year, "exam_number": str(1000 + idx),
                                              "academic_record_id": rec, "evidence_ref": "synthetic-roster",
                                              "verified_at": now()})
            return rec

        for idx in range(1, 15):
            add_record(idx)
        cfg = {**settings.MVP_CONFIG, "academic_claims": True, "claim_candidate_approval": "synthetic-privacy"}
        with self.settings(MVP_CONFIG=cfg):
            self.assertEqual(14, len(identity.claim_candidates(applicant, 2025)))
            add_record(15)
            self.assertEqual(15, len(identity.claim_candidates(applicant, 2025)))
            add_record(16)
            self.assertEqual(15, len(identity.claim_candidates(applicant, 2025)))
            with self.settings(MVP_CONFIG={**cfg, "claim_candidate_limit": 3}):
                self.assertEqual(3, len(identity.claim_candidates(applicant, 2025)))

    def test_staff_can_list_reject_pending_claims_and_relink_with_audit(self):
        execute("UPDATE faheem_mvp.academic_records SET official_name='طالب تجريبي', normalized_name=%s WHERE id IN (%s, %s)",
                (arabic_key("طالب تجريبي"), self.records[1], self.records[2]))
        other = self.student("0912345691")
        cfg = {**settings.MVP_CONFIG, "academic_claims": True, "claim_candidate_approval": "synthetic-privacy"}
        with self.settings(MVP_CONFIG=cfg):
            first = identity.claim_candidates(self.account, 2025)[0]["candidate"]
            pending_id = identity.select_candidate(self.account, first)
            listing = command(42, "/pending_claims")
            self.assertIn(str(pending_id), listing)
            self.assertNotIn("0912345678", listing)
            self.assertNotIn("طالب تجريبي", listing)
            for unauthorized in ("/pending_claims", f"/reject_claim {pending_id} nope",
                                 f"/relink_account {self.account} {self.records[2]} nope"):
                with self.assertRaises(Rejected):
                    command(999, unauthorized)
            second = identity.claim_candidates(self.account, 2025)[0]["candidate"]
            with self.assertRaises(Rejected):
                identity.select_candidate(self.account, second)
            command(42, f"/reject_claim {pending_id} wrong-match")
            self.assertEqual("rejected", one("SELECT state FROM faheem_mvp.record_claims WHERE id=%s", (pending_id,))["state"])
            self.assertIsNotNone(one("SELECT 1 FROM faheem_mvp.security_audit WHERE action='academic_claim_rejected' AND subject_ref=%s",
                                     (str(pending_id),)))
            replacement_claim = identity.select_candidate(self.account, second)
            identity.approve_claim(replacement_claim, 42, "confirmed-first")
            shared_code = identity.invite_claim(42, other, self.records[1], "shared-invite")
            identity.approve_claim(identity.request_claim(other, shared_code), 42, "shared-confirmed")
            reply = command(42, f"/relink_account {self.account} {self.records[2]} verified-faculty-transfer")
            self.assertIn("استبدال", reply)
            self.assertEqual(self.records[2], one("""
                SELECT academic_record_id FROM faheem_mvp.academic_account_links
                WHERE account_id=%s AND ended_at IS NULL
            """, (self.account,))["academic_record_id"])
            self.assertEqual(self.records[1], one("""
                SELECT academic_record_id FROM faheem_mvp.academic_account_links
                WHERE account_id=%s AND ended_at IS NULL
            """, (other,))["academic_record_id"])
            self.assertIsNotNone(one("""
                SELECT 1 FROM faheem_mvp.security_audit
                WHERE action='academic_link_replaced' AND subject_ref=%s AND evidence_ref='verified-faculty-transfer'
            """, (f"{self.account}:{self.records[1]}->{self.records[2]}",)))
            with self.assertRaises(Rejected):
                command(42, f"/relink_account {self.account} {self.records[2]} duplicate-transfer")

    def test_record_search_filters_from_all_channels_and_directory_is_redacted(self):
        record = self.records[1]
        self.observe("search-fixture", 1)
        self.finish(self.prepare(), [self.row(1, 75)])
        insert("academic_account_links", {"account_id": self.account, "academic_record_id": record,
                                          "evidence_ref": "test-claim"})
        insert("telegram_bindings", {"account_id": self.account, "telegram_id": 45})
        token = identity._new_session(self.account)
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True}):
            session = self.client.session
            session["student_token"] = token
            session.save()
            response = self.client.post("/record-search", {"name": "طالب", "academic_year_id": self.year,
                                                           "course_id": self.course, "exam_number": "١"})
            self.assertContains(response, "طالب 1")
            self.assertContains(self.client.post("/record-search", {"name": "", "academic_year_id": "",
                                                                   "course_id": ""}), "طالب 1")
            self.assertIn("طالب 1", command(45, f"/find_record طالب | year={self.year} exam=1 course={self.course}"))
            self.assertNotIn("طالب 1", command(45, f"/find_record طالب | course={self.course + 1}"))
            url = "/api/v1/student/directory-search"
            headers = {"HTTP_AUTHORIZATION": "Bearer " + token}
            response = self.client.post(url, {"name": "طالب"}, content_type="application/json", **headers)
            self.assertEqual(403, response.status_code)
            with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "record_directory_approval": "synthetic-approval"}):
                response = self.client.post(url, {"name": "طالب"}, content_type="application/json", **headers)
                self.assertEqual(200, response.status_code)
                self.assertEqual(5, len(response.json()["items"]))
                self.assertEqual({"official_name", "department", "provenance"}, set(response.json()["items"][0]))

    def test_record_search_university_id_and_25_page_boundary_redacts_directory_cards(self):
        insert("departments", {"code": "CS", "name": "البرمجيات"}, ignore=True)
        for idx in range(1, 27):
            name = f"طالب بحث {idx:03d}"
            insert(
                "academic_records",
                {
                    "university_id": f"S07-{idx:03d}",
                    "official_name": name,
                    "normalized_name": name,
                    "department_code": "CS",
                    "provenance": "faculty",
                },
            )
        token = identity._new_session(self.account)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()

        config = {
            **settings.MVP_CONFIG,
            "academic_reads": True,
            "record_directory_approval": "synthetic-directory-approval",
        }
        with self.settings(MVP_CONFIG=config):
            p1_direct = academic.record_search(self.account, name="طالب بحث", page=1, directory=True)
            self.assertEqual(25, len(p1_direct["items"]))
            self.assertEqual(25, p1_direct["page_size"])
            self.assertTrue(p1_direct["has_more"])

            page1 = self.client.post(
                "/api/v1/student/directory-search",
                {"name": "طالب بحث", "page": 1},
                content_type="application/json",
                **headers,
            )
            self.assertEqual(200, page1.status_code)
            self.assertEqual(25, len(page1.json()["items"]))

            page2 = self.client.post(
                "/api/v1/student/directory-search",
                {"name": "طالب بحث", "page": 2},
                content_type="application/json",
                **headers,
            )
            self.assertEqual(200, page2.status_code)
            self.assertEqual(1, len(page2.json()["items"]))

            exact_api = self.client.post(
                "/api/v1/student/directory-search",
                {"university_id": "S07-026"},
                content_type="application/json",
                **headers,
            )
            self.assertEqual(200, exact_api.status_code)
            self.assertEqual(1, len(exact_api.json()["items"]))
            self.assertEqual({"official_name", "department", "provenance"}, set(exact_api.json()["items"][0]))
            self.assertEqual("طالب بحث 026", exact_api.json()["items"][0]["official_name"])

            exact_web = self.client.post("/record-search", {"university_id": "S07-026", "scope": "directory"})
            self.assertEqual(200, exact_web.status_code)
            self.assertIn("طالب بحث 026", exact_web.content.decode())

            row = one("SELECT telegram_id FROM faheem_mvp.telegram_bindings WHERE account_id=%s", (self.account,))
            tg_id = row["telegram_id"] if row else insert("telegram_bindings", {"account_id": self.account, "telegram_id": 707}, returning="telegram_id")
            tg_search = command(tg_id, "/directory | university_id=S07-026")
            self.assertIn("طالب بحث 026", tg_search)

    def test_tip_is_private_until_review_and_can_be_withdrawn(self):
        config = {**settings.MVP_CONFIG, "contribution_policy": "test-approval", "content_reads": True}
        with self.settings(MVP_CONFIG=config):
            entry = content.create_tip(self.account, self.course, 2025, "test-rights", "نصيحة دراسية", "راجع أمثلة المحاضرة أولاً.")
            content.edit_tip(self.account, entry, "نصيحة محدثة", "راجع أمثلة التمارين أولاً.")
            content.submit_tip(self.account, entry)
            self.assertEqual([], content.published_tips(self.course))
            command(42, f"/moderate_tip {entry} approve test-moderation")
            self.assertEqual("نصيحة محدثة", content.published_tips(self.course)[0]["title"])
            with self.assertRaises(Rejected):
                content.edit_tip(self.account, entry, "تعديل مباشر", "محاولة تعديل نص معتمد.")
            command(42, f"/moderate_tip {entry} withdraw test-takedown")
            self.assertEqual([], content.published_tips(self.course))

    def test_staff_reviews_scanner_verified_contribution_before_approval(self):
        body = b"%PDF-1.7 synthetic contribution"
        preview = Mock()
        preview.pdf.return_value = body
        preview.document.return_value = "sent"
        scanner = Mock(is_success=True)
        scanner.json.return_value = {"clean": True, "digest": digest(body)}
        config = {**settings.MVP_CONFIG, "contribution_policy": "test-rights",
                  "scanner_url": "https://scanner.invalid", "scanner_token": "fixture"}
        with self.settings(MVP_CONFIG=config):
            entry = content.submit_contribution(self.account, self.course, "مساهمة تجريبية", "test-rights",
                                                "telegram-fixture", year=2025, category="reference")
            with self.assertRaises(Rejected):
                command(42, f"/approve_content {entry} test-moderation")
            accept_update({"update_id": 100, "message": {"from": {"id": 42, "is_bot": False},
                           "chat": {"id": 42, "type": "private"}, "text": f"/review_content {entry}"}})
            with patch("apps.mvp.content.httpx.post", return_value=scanner):
                self.assertTrue(handle_one(preview))
                preview.document.assert_called_once_with(42, body, filename="faheem-contribution.pdf")
                command(42, f"/approve_content {entry} test-moderation")
                drive = Mock()
                drive.stage_copy.return_value = "managed-contribution-fixture"
                self.assertTrue(content.publish_contribution(entry, preview, drive))
            result = one("""
                SELECT c.state,c.scanner_state,c.scanner_digest,m.category,m.academic_year_id FROM faheem_mvp.contributions c
                JOIN faheem_mvp.educational_materials m ON m.id=c.material_id WHERE c.id=%s
            """, (entry,))
            self.assertEqual({"state": "published", "scanner_state": "clean", "scanner_digest": digest(body),
                              "category": "reference", "academic_year_id": self.year}, result)
            auth = {"HTTP_AUTHORIZATION": "Bearer " + identity._new_session(self.account)}
            response = self.client.get(f"/api/v1/student/contributions/{entry}", **auth)
            self.assertEqual(200, response.status_code)
            self.assertEqual("published", response.json()["state"])
            self.assertNotIn("scanner_digest", response.json())
            other = {"HTTP_AUTHORIZATION": "Bearer " + identity._new_session(self.student("0912345688"))}
            self.assertEqual(404, self.client.get(f"/api/v1/student/contributions/{entry}", **other).status_code)

    def test_rescan_and_terminal_reextract_require_operations_scope(self):
        config = {**settings.MVP_CONFIG, "official_ingestion": True}
        with self.settings(MVP_CONFIG=config):
            with self.assertRaises(Rejected):
                command(43, "/rescan test-root test-ticket")
            receipt = operations.request_rescan(42, "test-root", "test-ticket")
            self.assertEqual(receipt, operations.request_rescan(42, "test-root", "test-repeat"))
            self.observe("marks", 1)
            job = self.prepare()
            self.assertEqual("blocked", self.finish(job, [self.row(1, 80)], context=False))
            self.assertEqual(job["id"], operations.reextract(42, job["id"], "test-person-reviewed"))
            self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 80)]))
            terminal = one("SELECT state FROM faheem_mvp.processing_attempts WHERE job_id=%s AND attempt=1", (job["id"],))
            self.assertEqual("blocked", terminal["state"])

    def test_outbox_failure_defers_only_that_event_and_retry_keeps_receipt_unique(self):
        emit("MarksReextractionRequested", "broken-fixture", {"operation_id": "test-item"})
        emit("AdministrativeNotificationRequired", "healthy-fixture", {"code": "STUDENT_REGISTERED"})
        broken = one("SELECT id FROM faheem_mvp.outbox_events WHERE effect_key='broken-fixture'")["id"]
        healthy = one("SELECT id FROM faheem_mvp.outbox_events WHERE effect_key='healthy-fixture'")["id"]
        with patch("apps.mvp.operations.enqueue", side_effect=RuntimeError), patch("apps.mvp.operations.queue_connection"):
            operations.dispatch_events()
        self.assertEqual("OUTBOX_CONSUMER_FAILED", operations.operation_status(broken)["failure_code"])
        self.assertIsNotNone(operations.operation_status(healthy)["delivered_at"])
        self.assertFalse(one("SELECT 1 FROM faheem_mvp.consumer_receipts WHERE event_id=%s", (broken,)))
        command(42, f"/retry_outbox {broken} test-recovery")
        with patch("apps.mvp.operations.enqueue") as enqueue, patch("apps.mvp.operations.queue_connection"):
            operations.dispatch_events()
            operations.dispatch_events()
        enqueue.assert_called_once()
        self.assertIsNotNone(operations.operation_status(broken)["delivered_at"])

    def test_local_poll_accepts_the_same_durable_updates_as_webhook(self):
        token = callback_token(42, "/stats")
        msg = {"update_id": 421, "message": {"from": {"id": 42, "is_bot": False},
               "chat": {"id": 42, "type": "private"}, "text": "/help"}}
        cb = {"update_id": 422, "callback_query": {"id": "cb-poll", "from": {"id": 42, "is_bot": False},
              "message": {"chat": {"id": 42, "type": "private"}}, "data": token}}
        config = {**settings.MVP_CONFIG, "telegram_token": "fixture-live", "telegram_polling_token": "fixture-local",
                  "telegram_secret": "synthetic-secret"}
        with self.settings(DEBUG=True, MVP_PUBLIC_URL="https://faheem.invalid", MVP_CONFIG=config):
            with patch("apps.mvp.management.commands.mvp.Telegram") as client:
                bot = client.return_value
                bot.call.side_effect = [
                    {"ok": True, "result": {"url": ""}},
                    {"ok": True, "result": [msg, msg, cb]},
                    {"ok": True},
                ]
                poll_telegram(once=True)
                client.assert_called_with("fixture-local")
                self.assertEqual(["message", "callback_query"], bot.call.call_args_list[1].args[1]["allowed_updates"])
                bot.answer_callback.assert_called_once_with("cb-poll", None, show_alert=False)
                self.assertEqual(2, bot.message.call_count)
                self.assertEqual("Webhook installed.", call_command("mvp", "telegram-webhook", "install"))
                self.assertEqual(["message", "callback_query"], bot.call.call_args_list[2].args[1]["allowed_updates"])
        for update_id in (421, 422):
            receipt = one("SELECT completed_at,payload FROM faheem_mvp.telegram_updates WHERE update_id=%s", (update_id,))
            self.assertIsNotNone(receipt["completed_at"])
            self.assertEqual("", receipt["payload"])

    def test_managed_repair_swaps_only_the_copy_and_records_old_provider(self):
        revision, _ = self.observe("marks", 1)
        self.finish(self.prepare(), [self.row(1, 75)])
        source_pdf = b"%PDF-1.7 test managed repair"
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s WHERE id=%s",
                (digest(source_pdf), len(source_pdf), revision))
        ref = one("SELECT snapshot_ref FROM faheem_mvp.source_revisions WHERE id=%s", (revision,))["snapshot_ref"]
        drive = Mock()
        drive.verified_copy.return_value = False
        drive.stage_copy.return_value = "verified-replacement"
        with TemporaryDirectory() as tmp:
            snapshots = Path(tmp, "snapshots")
            snapshots.mkdir()
            (snapshots / f"{ref}.pdf").write_bytes(source_pdf)
            with self.settings(MVP_PRIVATE_ROOT=Path(tmp), MVP_CONFIG={**settings.MVP_CONFIG, "official_ingestion": True}):
                storage.reconcile_copies(drive)
        self.assertEqual("verified-replacement", one("SELECT provider_id FROM faheem_mvp.managed_copies")["provider_id"])
        self.assertEqual("copy-marks", one("SELECT provider_id FROM faheem_mvp.retired_managed_files")["provider_id"])
        self.assertEqual(75, self.grades()[0]["final_mark"])

    def test_delivery_stays_terminal_if_telegram_outcome_is_unknown(self):
        self.observe("marks", 1)
        self.finish(self.prepare(), [self.row(1, 75)])
        insert("academic_account_links", {"account_id": self.account, "academic_record_id": self.records[1],
                                          "evidence_ref": "test-claim"})
        insert("telegram_bindings", {"account_id": self.account, "telegram_id": 109})
        settings_map = {**settings.MVP_CONFIG, "pdf_renderer": "mock", "telegram_token": "mock", "academic_reads": True}
        send = Mock(return_value="unknown")
        with self.settings(MVP_CONFIG=settings_map), patch("apps.mvp.web_urls.render_pdf", return_value=b"%PDF-test"):
            report_id = reports.request_report(self.account, self.scope)
            reports.process_reports(send)
            reports.process_reports(send)
            self.assertEqual("unknown", reports.report_status(self.account, report_id)["state"])
        send.assert_called_once_with(109, b"%PDF-test")

    def test_identity_merge_moves_grade_and_clears_old_projection(self):
        self.observe("marks", 1)
        self.finish(self.prepare(), [self.row(1, 75)])
        operations.dispatch_events()
        target = insert("academic_records", {"official_name": "طالب تجريبي", "normalized_name": "طالب تجريبي",
                                              "provenance": "faculty"}, returning="id")
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_claims": True}):
            identity_repair.move_official_identity(42, self.records[1], target, "test-faculty-authorized")
        self.assertEqual(target, self.grades()[0]["academic_record_id"])
        self.assertEqual(75, self.grades()[0]["final_mark"])
        self.assertIsNone(one("SELECT result FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s",
                              (self.records[1],))["result"])

    def test_admin_help_and_user_list_are_scoped_and_redacted(self):
        self.assertNotIn("/users", command(90, "/help"))
        self.assertIn("/users", command(42, "/help"))
        with self.assertRaises(Rejected):
            command(90, "/users")
        listing = command(42, "/users")
        self.assertIn('"bound":false', listing)
        self.assertNotIn("0912345678", listing)
        self.assertNotIn("طالب تجريبي", listing)

    def test_course_rank_does_not_depend_on_year_end_projection(self):
        self.observe("marks", 1)
        self.finish(self.prepare(), [self.row(1, 75), self.row(2, 75), self.row(3, 55)])
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True, "ranking_ties": "competition",
                                       "ranking_approval": "synthetic-test"}):
            ranking = academic.rankings("course", str(self.scope))
        self.assertEqual([1, 1, 3], [row["position"] for row in ranking])
        self.assertEqual(["75.00", "75.00", "55.00"], [row["score"] for row in ranking])

    def test_carried_override_requires_ready_period_and_keeps_official_mark(self):
        record = self.records[1]
        insert("departments", {"code": "TEST", "name": "قسم تجريبي"})
        insert("curriculum_courses", {"course_id": self.course, "department_code": "TEST", "semester": 1,
                                      "evidence_ref": "test-curriculum"})
        execute("UPDATE faheem_mvp.academic_records SET department_code='TEST' WHERE id=%s", (record,))
        config = {**settings.MVP_CONFIG, "policy_activation": True, "open_academic_year": 2025}
        with self.settings(MVP_CONFIG=config):
            policy = academic.stage_policy({"version": "test-period", "authority_ref": "faculty-test", "first_year": 2025,
                "last_year": 2025, "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                                             "promotion_limit": 4, "assistance": []}})
            academic.activate_policy(policy, 42, "faculty-test")
            reference.import_enrollments({"source_ref": "test-enrollment",
                "assessments": [{"scope_id": self.scope, "exam_numbers": ["1"]}]}, digest("enrollment"))
            reference.confirm_year_end(record, self.year, 1, 42, "test-complete")
            self.observe("marks", 1)
            self.finish(self.prepare(), [self.row(1, 55)])
            operations.dispatch_events()
            result = one("SELECT result FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s",
                         (record,))["result"]
            self.assertEqual([self.course], result["carried_courses"])
            academic.set_carried_override(42, record, self.year, self.course, False, "FACULTY_REVIEW", "test-decision")
            operations.dispatch_events()
        ledger = one("SELECT was_carried,is_carried,signer FROM faheem_mvp.carried_course_overrides")
        self.assertEqual({"was_carried": True, "is_carried": False, "signer": 42}, ledger)
        self.assertEqual(55, self.grades()[0]["final_mark"])
        result = one("SELECT result FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s", (record,))["result"]
        self.assertEqual([], result["carried_courses"])

    def test_teaching_dispatch_yields_to_due_marks_but_admits_one_aged_import(self):
        self.observe("official-priority-fixture", 1)
        publication_job = self.prepare()
        root = {"id": "priority-library", "academic_year_id": self.year, "evidence_ref": "synthetic",
                "approved_at": "2025-01-01"}
        insert("faculty_roots", root)
        file = insert("drive_files", {"root_id": root["id"], "provider_id": "priority-material", "parent_id": root["id"],
                                     "name": "Lecture.pdf", "availability": "available"}, returning="id")
        observations = {}
        for version in (1, 2, 3):
            revision = insert("source_revisions", {"file_id": file, "digest": digest(str(version)),
                              "byte_size": 5, "snapshot_ref": uuid4()}, returning="id")
            observations[version] = insert("source_metadata_observations", {
                "file_id": file, "revision_id": revision, "provider_version": version, "modified_at": "2025-10-01",
                "created_at": "2025-09-01", "discovery_order": version,
            }, returning="id")
            content.queue_teaching(Mock(), root, "priority-material", version)
        flags = {**settings.MVP_CONFIG, "official_ingestion": True, "content_publication": True}
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.content.publish_teaching", return_value="published") as publish:
            content.process_teaching(Mock())
            publish.assert_not_called()
            execute("""
                UPDATE faheem_mvp.source_metadata_observations
                SET observed_at=now()-CASE WHEN id=%s THEN interval '25 minutes' ELSE interval '20 minutes' END
                WHERE id=ANY(%s)
            """, (observations[2], [observations[2], observations[3]]))
            execute("""
                UPDATE faheem_mvp.faculty_material_jobs SET next_attempt_at=now()+interval '1 minute'
                WHERE observation_id=%s
            """, (observations[2],))
            content.process_teaching(Mock())
            self.assertEqual([3], [call.args[3] for call in publish.call_args_list])
            execute("""
                UPDATE faheem_mvp.faculty_material_jobs SET next_attempt_at=now()-interval '1 minute'
                WHERE observation_id=%s
            """, (observations[2],))
            execute("""
                UPDATE faheem_mvp.processing_jobs SET state='waiting_source',next_attempt_at=now()+interval '1 minute'
                WHERE id=%s
            """, (publication_job["id"],))
            content.process_teaching(Mock())
            self.assertEqual([3, 2, 1], [call.args[3] for call in publish.call_args_list])

    def test_teaching_worker_requires_validation_then_archives_previous_revision(self):
        root = {"id": "test-library", "academic_year_id": self.year, "scope_id": None,
                "evidence_ref": "synthetic", "approved_at": "2025-01-01"}
        insert("faculty_roots", root)
        insert("teaching_roots", {"root_id": root["id"], "course_id": self.course, "category": "lecture",
                                  "rights_ref": "synthetic-rights"})
        file = insert("drive_files", {"root_id": root["id"], "provider_id": "test-material", "parent_id": root["id"],
                                      "name": "Lecture.pdf", "availability": "available"}, returning="id")
        drive = Mock()
        config = {**settings.MVP_CONFIG, "content_publication": True, "content_reads": True, "ingestion_token": "mock"}
        with TemporaryDirectory() as tmp, self.settings(MVP_PRIVATE_ROOT=Path(tmp), MVP_CONFIG=config):
            snapshots = Path(tmp, "snapshots")
            snapshots.mkdir()
            for version in (1, 2):
                data = f"%PDF-1.7 synthetic teaching revision {version}".encode()
                checksum, ref = digest(data), f"snapshot-{version}"
                (snapshots / f"{ref}.pdf").write_bytes(data)
                revision = insert("source_revisions", {"file_id": file, "digest": checksum,
                                  "byte_size": len(data), "snapshot_ref": ref}, returning="id")
                insert("source_metadata_observations", {"file_id": file, "revision_id": revision, "provider_version": version,
                       "modified_at": f"2025-10-0{version}", "created_at": "2025-10-01", "discovery_order": version})
                drive.metadata.return_value = {"version": str(version), "parents": [root["id"]], "trashed": False}
                drive.stage_copy.return_value = f"copy-{version}"
                validated = Mock(status_code=200)
                validated.json.return_value = {"safe": True, "pdf_digest": checksum}
                content.queue_teaching(drive, root, "test-material", version)
                with patch("apps.mvp.content.request_json", return_value=validated) as validator:
                    content.process_teaching(drive)
                    self.assertEqual("/v1/validate-pdf", validator.call_args.args[1])
            self.assertEqual(1, content.catalogue()["total"])
            self.assertEqual(2, content.catalogue(archive=True)["total"])

    def test_policy_supersession_rollback_and_promotion_override_enforce_scope_and_audit(self):
        config = {**settings.MVP_CONFIG, "policy_activation": True, "open_academic_year": 2025, "academic_reads": True}
        insert("telegram_admins", {"telegram_id": 44, "role": "admin", "scopes": json_value(["operations"])})
        base_rules = {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                      "promotion_limit": 4, "assistance": []}
        base_payload = {"version": "pol-v1", "first_year": 2025, "last_year": 2026,
                        "authority_ref": "decree-v1", "citation": "Council 1", "rules": base_rules}
        with self.settings(MVP_CONFIG=config):
            v1_id = command(42, "/stage_policy " + json.dumps(base_payload)).split()[-1]
            command(42, f"/activate_policy {v1_id} decree-v1")

            # Non-policy admin is forbidden from rolling back or overriding promotion limits.
            with self.assertRaises(Rejected):
                command(44, f"/rollback_policy {v1_id} rb-auth ERR_RB")
            with self.assertRaises(Rejected):
                command(44, "/promotion_override 2025 6 YEAR_Y_LIMIT ov-auth")

            # Active policy rules and authority cannot be edited in SQL.
            with self.assertRaises(DatabaseError), transaction.atomic():
                execute("UPDATE faheem_mvp.academic_policies SET authority_ref='tampered' WHERE id=%s", (v1_id,))

            # Overlapping un-superseded policy cannot activate.
            conflict_payload = {**base_payload, "version": "pol-conflict", "authority_ref": "decree-conflict"}
            conflict_id = command(42, "/stage_policy " + json.dumps(conflict_payload)).split()[-1]
            with self.assertRaisesMessage(Rejected, "POLICY_PERIOD_CONFLICT"):
                command(42, f"/activate_policy {conflict_id} decree-conflict")

            # Explicit supersession previews rule diff and supersedes v1 without mutating v1 rules/authority.
            v2_rules = {**base_rules, "promotion_limit": 5}
            v2_payload = {**base_payload, "version": "pol-v2", "authority_ref": "decree-v2",
                          "supersedes_version": "pol-v1", "rules": v2_rules}
            v2_id = command(42, "/stage_policy " + json.dumps(v2_payload)).split()[-1]
            preview = json.loads(command(42, f"/policy {v2_id}"))
            self.assertIn("promotion_limit", preview["changed_rules"])
            self.assertEqual(5, preview["rule_diffs"]["promotion_limit"]["after"])
            self.assertEqual("decree-v1", preview["prior_authority_ref"])
            command(42, f"/activate_policy {v2_id} decree-v2")
            self.assertIsNotNone(one("SELECT superseded_at FROM faheem_mvp.academic_policies WHERE id=%s", (v1_id,))["superseded_at"])

            # Audited rollback marks v2 rolled back and restores immutable v1 cleanly.
            reply = command(42, f"/rollback_policy {v2_id} rollback-proof POLICY_REVERTED")
            self.assertIn("استعادة النسخة السابقة", reply)
            v1_row = one("SELECT superseded_at,authority_ref FROM faheem_mvp.academic_policies WHERE id=%s", (v1_id,))
            v2_row = one("SELECT rolled_back_at FROM faheem_mvp.academic_policies WHERE id=%s", (v2_id,))
            self.assertIsNone(v1_row["superseded_at"])
            self.assertIsNotNone(v2_row["rolled_back_at"])
            events = query("SELECT event_type,authority_ref,prior_authority_ref FROM faheem_mvp.academic_policy_events ORDER BY id")
            self.assertEqual(["activated", "superseded", "rolled_back"], [row["event_type"] for row in events])
            self.assertIn("policy_superseded", command(42, "/audit"))
            self.assertIn("policy_rolled_back", command(42, "/audit"))

    def test_s08_role_revocation_purges_callbacks_and_recovery_revokes_sessions(self):
        from ..telegram import callback_token
        command(42, "/admin 91 operations")
        cb_token = callback_token(91, "/stats")
        self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.telegram_callbacks WHERE telegram_id=91")["total"])
        command(42, "/admin 91 disable")
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.telegram_callbacks WHERE telegram_id=91")["total"])
        with self.assertRaises(Rejected):
            command(91, "/stats")
        self.assertTrue(cb_token)

        insert("telegram_bindings", {"account_id": self.account, "telegram_id": 42})
        identity._new_session(self.account)
        self.assertGreaterEqual(one("SELECT count(*) AS total FROM faheem_mvp.student_sessions WHERE account_id=%s", (self.account,))["total"], 1)
        callback_token(42, "/audit")

        command(42, "/recovery_approver 101 enable appr-1")
        command(42, "/recovery_approver 102 enable appr-2")
        req_reply = command(101, "/request_recovery 42 420 rec-proof")
        rec_id = req_reply.split()[-1]
        self.assertEqual("تم تسجيل الموافقة.", command(101, f"/recover {rec_id}"))
        self.assertEqual("تم الاسترداد.", command(102, f"/recover {rec_id}"))
        self.assertFalse(one("SELECT active FROM faheem_mvp.telegram_admins WHERE telegram_id=42")["active"])
        self.assertTrue(one("SELECT active FROM faheem_mvp.telegram_admins WHERE telegram_id=420")["active"])
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.student_sessions WHERE account_id=%s", (self.account,))["total"])
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.telegram_callbacks WHERE telegram_id=42")["total"])

    def test_s08_alert_aggregation_window_manual_resend_audit_and_partial_dispositions(self):
        from ..operations import dispatch_events, operation_status, resend, send_alerts
        from ..publication import emit

        insert("telegram_admins", {"telegram_id": 4242, "role": "admin", "scopes": json_value(["alerts"])})
        emit("AdministrativeNotificationRequired", "s08-agg-1", {"code": "PROCESSING_DELAYED"})
        emit("AdministrativeNotificationRequired", "s08-agg-2", {"code": "DRIVE_SCAN_DELAYED"})
        send = Mock(side_effect=["failed", "sent"])
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "alert_window_minutes": 10}):
            dispatch_events()
            send_alerts(send)
            self.assertEqual(0, send.call_count)
            execute("UPDATE faheem_mvp.notification_attempts SET updated_at=now()-interval '15 minutes' WHERE telegram_id=4242")
            send_alerts(send)
            self.assertEqual(1, send.call_count)
            self.assertIn("تأخّر معالجة ملف العلامات · 1", send.call_args_list[0].args[1])
            self.assertIn("تعذّرت مزامنة أحد المصادر · 1", send.call_args_list[0].args[1])

            failed_id = one("SELECT id FROM faheem_mvp.notification_attempts WHERE telegram_id=4242 AND state='failed' LIMIT 1")["id"]
            resend(42, failed_id, "MANUAL_RETRY_PROOF")
            send_alerts(send)
            self.assertEqual(2, send.call_count)
            audit_out = command(42, "/registration_audit action=alert_manual_resend_requested")
            self.assertIn("alert_manual_resend_requested", audit_out)

        self.observe("s08-marks", 1)
        job = self.prepare()
        status_data = operation_status(str(job["id"]))
        self.assertIn("row_dispositions", status_data)
