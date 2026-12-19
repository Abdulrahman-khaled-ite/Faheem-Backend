from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.db import DatabaseError, connection
from django.test import SimpleTestCase, TestCase

from .. import academic, identity, operations, telegram
from ..academic import calculate, format_percentage, refresh_evaluation, refresh_evaluations, student_results
from ..identity import _new_session
from ..publication import invalidate
from ..reference import (
    import_catalogue, import_enrollments, import_roster, confirm_year_end,
    preview_catalogue, preview_enrollments, preview_roster,
)
from ..support import Rejected, digest, encoded, execute, insert, json_value, one, query
from ..web_urls import report_html
from .test_publication import PublicationFixture


class AcademicEvaluationTest(SimpleTestCase):
    def test_scoped_assistance_needs_matching_department_study_year_and_period(self):
        rules = {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                 "promotion_limit": 4, "assistance": [{"outstanding": 1, "candidate_mark": 58, "courses": 1,
                      "first_year": 2025, "last_year": 2025, "study_years": [4], "departments": ["TEST"],
                      "authority_ref": "synthetic-decree"}]}
        results = [{"course_id": 1, "study_year": 4, "official_order": 1, "final_mark": 58}]
        applied = calculate(results, rules, [1], True, study_year=4, department="TEST", academic_start_year=2025)
        outside = calculate(results, rules, [1], True, study_year=4, department="TEST", academic_start_year=2026)
        self.assertEqual("synthetic-decree", applied["assistance_authority"])
        self.assertEqual("58.00", applied["cumulative"])
        self.assertEqual([1], outside["outstanding_courses"])

    def test_each_attempt_uses_the_policy_approved_for_its_own_year(self):
        earlier = {"pass_mark": 65, "eligible_session_orders": [1], "include_missing_attempts": False,
                   "promotion_limit": 4, "assistance": []}
        later = {**earlier, "pass_mark": 55, "eligible_session_orders": [2]}
        attempts = [
            {"course_id": 12, "study_year": 2, "official_order": 2, "final_mark": 57, "academic_year_id": 2},
            {"course_id": 11, "study_year": 1, "official_order": 1, "final_mark": 60, "academic_year_id": 1},
        ]
        result = calculate(attempts, later, [11, 12], True, period_rules={1: earlier, 2: later})
        self.assertEqual([11], result["outstanding_courses"])
        self.assertEqual("57.00", result["cumulative"])
        self.assertIsNone(result["annual"][1])

    def test_latest_eligible_attempt_deduplication_original_year_and_assistance(self):
        results = [dict(zip(("course_id", "study_year", "official_order", "final_mark"), values))
                   for values in [(8, 1, 2, 72), (9, 2, 2, 58), (8, 1, 1, 91), (7, 1, 1, 80)]]
        policy = {"pass_mark": 60, "eligible_session_orders": [1, 2], "include_missing_attempts": False,
                  "promotion_limit": 4, "assistance": [{"outstanding": 1, "candidate_mark": 58, "courses": 1}]}
        result = calculate(results, policy, [7, 8, 9], True)
        self.assertEqual(72, result["effective_courses"][8]["mark"])
        self.assertEqual(2, result["attempt_counts"][8])
        self.assertEqual({"study_year": 2, "mark": 58, "outcome": "passed_assistance"}, result["effective_courses"][9])
        self.assertEqual("76.00", result["annual"][1])
        self.assertEqual("58.00", result["annual"][2])
        self.assertEqual("70.00", result["cumulative"])
        self.assertIsNone(result["annual"][3])
        pending = calculate(results, policy, [7, 8, 9, 10], True)
        self.assertEqual("pending", pending["state"])
        self.assertEqual([10], pending["never_attempted"])
        self.assertIsNone(pending["promotion"])

    def test_f18_worked_cases_latest_55_over_80_repeated_fails_absence_incomplete_and_ambiguous_order(self):
        # Unsorted attempts: 80 in earlier session vs 55 in later eligible session; lower 55 must win.
        policy = {"pass_mark": 50, "eligible_session_orders": [1, 2], "include_missing_attempts": False,
                  "absent_handling": "fail", "promotion_limit": 4, "assistance": []}
        attempts = [
            {"course_id": 101, "study_year": 1, "start_year": 2024, "academic_year": "2024-2025",
             "official_order": 1, "session": "الأولى", "final_mark": 80, "scope_id": 1, "source_revision_id": 11},
            {"course_id": 101, "study_year": 1, "start_year": 2025, "academic_year": "2025-2026",
             "official_order": 2, "session": "التكميلية", "final_mark": 55, "scope_id": 2, "source_revision_id": 12},
            # Course 102 failed across 5 attempts -> still 1 unique carry, and absent counts as failed with no numeric mark.
            {"course_id": 102, "study_year": 1, "start_year": 2024, "academic_year": "2024-2025",
             "official_order": 1, "final_mark": 30, "scope_id": 3, "source_revision_id": 13},
            {"course_id": 102, "study_year": 1, "start_year": 2024, "academic_year": "2024-2025",
             "official_order": 2, "final_mark": 40, "scope_id": 4, "source_revision_id": 14},
            {"course_id": 102, "study_year": 1, "start_year": 2025, "academic_year": "2025-2026",
             "official_order": 1, "final_mark": 42, "scope_id": 5, "source_revision_id": 15},
            {"course_id": 102, "study_year": 1, "start_year": 2025, "academic_year": "2025-2026",
             "official_order": 2, "final_mark": None, "missing_reason": "absent", "scope_id": 6, "source_revision_id": 16},
        ]
        res = calculate(attempts, policy, [101, 102], True)
        self.assertEqual("evaluated", res["state"])
        self.assertEqual(55, res["effective_courses"][101]["mark"])
        self.assertEqual(2025, res["actual_pass_periods"][101]["start_year"])
        self.assertEqual(1, res["actual_pass_periods"][101]["original_study_year"])
        self.assertEqual([102], res["carried_courses"])
        self.assertEqual(4, res["attempt_counts"][102])
        self.assertEqual("55.00", res["annual"][1])
        self.assertEqual("55.00%", res["cumulative_percentage"])
        self.assertEqual([12, 16], res["source_revisions"])
        self.assertEqual("promoted", res["academic_outcome"])
        self.assertEqual("within_limit", res["carry_status"])

        # All failed -> null/unavailable averages, never fabricated 0.00.
        all_failed = calculate(
            [{"course_id": 102, "study_year": 2, "start_year": 2025, "official_order": 1,
              "final_mark": None, "missing_reason": "absent"}],
            policy, [102], True,
        )
        self.assertEqual("evaluated", all_failed["state"])
        self.assertIsNone(all_failed["cumulative"])
        self.assertIsNone(all_failed["cumulative_percentage"])
        self.assertIsNone(all_failed["annual"][2])
        self.assertEqual([], all_failed["source_revisions"])

        # Incomplete attempt (blank/unreadable) with include_missing_attempts=True holds period pending.
        inc = calculate(
            [{"course_id": 101, "study_year": 1, "start_year": 2025, "official_order": 1,
              "final_mark": None, "missing_reason": "unreadable"}],
            {**policy, "include_missing_attempts": True}, [101], True,
        )
        self.assertEqual("pending", inc["state"])
        self.assertIn("INCOMPLETE_ATTEMPTS", inc["completeness_defects"])
        self.assertIsNone(inc["promotion"])

        # Tied official order on distinct attempts for one course blocks evaluation.
        tied = calculate(
            [{"course_id": 101, "study_year": 1, "start_year": 2025, "official_order": 1, "final_mark": 70, "scope_id": 1},
             {"course_id": 101, "study_year": 1, "start_year": 2025, "official_order": 1, "final_mark": 55, "scope_id": 2}],
            policy, [101], True,
        )
        self.assertEqual("blocked", tied["state"])
        self.assertEqual("OFFICIAL_ORDER_AMBIGUOUS", tied["blocking_reason"])
        self.assertEqual([101], tied["ambiguous_order_courses"])
        self.assertIsNone(tied["promotion"])

    def test_f18_f19_decree_boundaries_58_59_and_9_10_with_supplementary_graduation_and_shared_percentage(self):
        # Multiple assistance rules sharing candidate marks 58 and 59 across 1, 5, and 9/10 boundaries.
        policy = {
            "pass_mark": 60,
            "eligible_session_orders": [1, 2],
            "include_missing_attempts": False,
            "promotion_limit": 4,
            "assistance": [
                {"outstanding": 1, "candidate_mark": 58, "courses": 1, "scope": "standard", "authority_ref": "std-58"},
                {"outstanding": 5, "candidate_mark": 58, "courses": 1, "scope": "standard", "authority_ref": "std-56-58"},
                {"outstanding": 9, "candidate_mark": 59, "courses": 2, "scope": "exceptional",
                 "first_year": 2025, "last_year": 2025, "departments": ["CS"], "authority_ref": "decree-167-2026"},
            ],
            "supplementary": {"min_outstanding": 1, "max_outstanding": 4, "study_years": [4, 5], "departments": ["CS"]},
            "graduation": {"final_study_year": 5, "departments": ["CS"], "authority_ref": "grad-rule"},
        }
        # Illustrative 58/1-carry -> passed_with_assistance while keeping original 58 numeric mark in means.
        passed_assist = calculate(
            [{"course_id": 1, "study_year": 1, "start_year": 2025, "official_order": 1, "final_mark": 80},
             {"course_id": 2, "study_year": 1, "start_year": 2025, "official_order": 1, "final_mark": 60},
             {"course_id": 3, "study_year": 2, "start_year": 2025, "official_order": 1, "final_mark": 58}],
            policy, [1, 2, 3], True, study_year=5, department="CS", academic_start_year=2025,
        )
        self.assertEqual("evaluated", passed_assist["state"])
        self.assertEqual("passed_with_assistance", passed_assist["academic_outcome"])
        self.assertEqual("applied_standard", passed_assist["assistance_status"])
        self.assertEqual("66.00", passed_assist["cumulative"])
        self.assertEqual("70.00%", passed_assist["annual_percentages"][1])
        self.assertEqual("58.00%", passed_assist["annual_percentages"][2])
        self.assertTrue(passed_assist["graduation_eligible"])
        self.assertEqual("eligible", passed_assist["graduation_status"])

        # Illustrative 9-carry / 2x59 decree (out-of-scope department gets failed, in-scope CS gets assisted to 7 carries).
        rows_9 = (
            [{"course_id": idx, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 59}
             for idx in range(1, 3)]
            + [{"course_id": idx, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 40}
               for idx in range(3, 10)]
            + [{"course_id": 10, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 80}]
        )
        in_scope = calculate(rows_9, policy, list(range(1, 11)), True,
                             study_year=4, department="CS", academic_start_year=2025)
        out_scope = calculate(rows_9, policy, list(range(1, 11)), True,
                              study_year=4, department="NET", academic_start_year=2025)
        self.assertEqual("applied_exceptional", in_scope["assistance_status"])
        self.assertEqual("decree-167-2026", in_scope["assistance_authority"])
        self.assertEqual(7, len(in_scope["carried_courses"]))
        self.assertEqual("59", str(in_scope["effective_courses"][1]["mark"]))
        self.assertEqual("not_applicable", out_scope["assistance_status"])
        self.assertEqual(9, len(out_scope["carried_courses"]))

        # Shared two-decimal rounding only after full division.
        self.assertEqual("80.33%", format_percentage(academic._decimal_mean([80, 81, 80])))
        self.assertIsNone(format_percentage(None))


@skipUnless(connection.vendor == "postgresql", "Faculty references require PostgreSQL")
class FacultyReferenceTest(TestCase):
    def setUp(self):
        self.catalogue = {"authority_ref": "synthetic-curriculum", "departments": [{"code": "COMMON", "name": "مشترك"}],
            "calendar": [{"start_year": year, "sessions": [{"order": 1, "name": "الأولى"}]} for year in (2025, 2026)],
            "courses": [{"code": "CS-SYNTH", "name": "البرمجة", "study_year": 1, "semester": 1,
                         "departments": ["COMMON"], "aliases": ["برمجة"], "offerings": [
                              {"year": year, "sessions": [1]} for year in (2025, 2026)]}]}

    def test_repeatable_catalogue_keeps_the_original_study_year_across_offerings(self):
        self.assertEqual({"courses": 1, "calendar_years": 2, "scopes_added": 2}, import_catalogue(self.catalogue, digest("catalogue")))
        self.assertEqual({"courses": 1, "calendar_years": 2, "scopes_added": 0}, import_catalogue(self.catalogue, digest("catalogue")))
        self.assertEqual(1, one("SELECT original_study_year_id FROM faheem_mvp.courses WHERE code='CS-SYNTH'")["original_study_year_id"])
        self.assertEqual(2, one("SELECT count(*) AS total FROM faheem_mvp.course_offerings")["total"])
        self.catalogue["courses"][0]["study_year"] = 2
        with self.assertRaises(Rejected):
            import_catalogue(self.catalogue, digest("altered-catalogue"))

    def test_roster_reuses_stable_record_and_rejects_competing_identity_in_one_year(self):
        import_catalogue(self.catalogue, digest("catalogue"))
        roster = {"start_year": 2025, "source_ref": "synthetic-faculty-roster",
                  "students": [{"university_id": "FAKE-1", "official_name": "طالب معياري", "exam_number": "00123"}]}
        self.assertEqual(1, import_roster(roster, digest("roster")))
        self.assertEqual(0, import_roster(roster, digest("roster")))
        roster["start_year"] = 2026
        self.assertEqual(1, import_roster(roster, digest("next-year")))
        self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.academic_records WHERE university_id='FAKE-1'")["total"])
        roster["students"][0]["university_id"] = "FAKE-2"
        with self.assertRaisesMessage(Rejected, "ANNUAL_NUMBER_CONFLICT"):
            import_roster(roster, digest("conflicting-roster"))
        self.assertIsNone(one("SELECT id FROM faheem_mvp.academic_records WHERE university_id='FAKE-2'"))

    def test_verified_roster_can_fill_missing_department_and_queue_evaluation(self):
        import_catalogue(self.catalogue, digest("catalogue"))
        student = {"university_id": "FAKE-DEPARTMENT", "official_name": "طالب معياري", "exam_number": "00123"}
        roster = {"start_year": 2025, "source_ref": "synthetic-faculty-roster", "students": [student]}
        self.assertEqual(1, import_roster(roster, digest(encoded(roster))))
        record = one("SELECT id FROM faheem_mvp.academic_records WHERE university_id='FAKE-DEPARTMENT'")["id"]
        invalidate(record)
        refresh_evaluation(record)

        student["department_code"] = "MISSING"
        with self.assertRaisesMessage(Rejected, "ROSTER_DEPARTMENT_UNKNOWN"):
            import_roster(roster, digest(encoded(roster)))
        student["department_code"] = "COMMON"
        self.assertEqual(0, import_roster(roster, digest(encoded(roster))))
        self.assertEqual(0, import_roster(roster, digest(encoded(roster))))
        self.assertEqual("COMMON", one("SELECT department_code FROM faheem_mvp.academic_records WHERE id=%s", (record,))["department_code"])
        self.assertEqual({"input_revision": 2, "computed_revision": 1}, one("""
            SELECT input_revision,computed_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s
        """, (record,)))
        events = query("SELECT payload FROM faheem_mvp.outbox_events WHERE type='AcademicDepartmentAssigned'")
        self.assertEqual([{"payload": {"record_ids": [record]}}], events)
        operations.dispatch_events()
        self.assertEqual({"input_revision": 2, "computed_revision": 2}, one("""
            SELECT input_revision,computed_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s
        """, (record,)))


@skipUnless(connection.vendor == "postgresql", "Enrollment reconciliation needs PostgreSQL")
class EnrollmentSnapshotTest(PublicationFixture, TestCase):
    def test_refresh_updates_retained_periods_and_removes_withdrawn_periods(self):
        self.seed()
        record = self.records[1]
        other = self.records[2]
        earlier = insert("academic_years", {"start_year": 2020, "label": "2020-2021"}, returning="id")
        for candidate in (record, other):
            for year in (earlier, self.year):
                insert("year_end_inputs", {"academic_record_id": candidate, "academic_year_id": year,
                                          "study_year_id": 1, "completeness_ref": "synthetic-completion"})
            invalidate(candidate)
        with self.assertNumQueries(10):
            refresh_evaluations([other, record])
        self.assertEqual({earlier, self.year}, {row["academic_year_id"] for row in query(
            "SELECT academic_year_id FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s", (record,))})

        execute("DELETE FROM faheem_mvp.year_end_inputs WHERE academic_record_id=%s AND academic_year_id=%s",
                (record, earlier))
        invalidate(record)
        refresh_evaluation(record)
        revision = one("SELECT computed_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s",
                       (record,))["computed_revision"]
        self.assertEqual([{"academic_year_id": self.year, "input_revision": revision}], query("""
            SELECT academic_year_id,input_revision FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s
        """, (record,)))

        execute("DELETE FROM faheem_mvp.year_end_inputs WHERE academic_record_id=%s", (record,))
        invalidate(record)
        refresh_evaluation(record)
        self.assertEqual([], query("SELECT 1 FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s",
                                  (record,)))
        self.assertEqual({earlier, self.year}, {row["academic_year_id"] for row in query(
            "SELECT academic_year_id FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s", (other,))})
        state = one("SELECT computed_revision,input_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s",
                    (record,))
        self.assertEqual(state["input_revision"], state["computed_revision"])

    def test_results_read_uses_one_snapshot_and_keeps_period_names_under_filters(self):
        self.seed()
        self.observe("snapshot-results", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 78)]))
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "Fixture",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        record = self.records[1]
        insert("academic_account_links", {"account_id": account, "academic_record_id": record, "evidence_ref": "fixture"})
        published = one("""
            SELECT c.id,c.name,v.committed_at FROM faheem_mvp.publication_scopes s
            JOIN faheem_mvp.publication_versions v ON v.scope_id=s.id AND v.version=s.version
            JOIN faheem_mvp.courses c ON c.id=s.course_id WHERE s.id=%s
        """, (self.scope,))
        unattempted = insert("courses", {"code": "SNAPSHOT-ONLY", "name": "مقرر دون علامة",
                             "original_study_year_id": 1}, returning="id")
        revision = one("SELECT input_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s",
                       (record,))["input_revision"]
        insert("annual_academic_evaluations", {"academic_record_id": record, "academic_year_id": self.year,
            "input_revision": revision, "result": json_value({"never_attempted": [unattempted],
                "attempt_counts": {str(published["id"]): 1}})})
        timestamp = one("SELECT computed_at FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s",
                        (record,))["computed_at"]

        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True}):
            with self.assertNumQueries(1):
                full = student_results(account)
            with self.assertNumQueries(1):
                filtered = student_results(account, course=unattempted)
        self.assertEqual(78, full["attempts"][0]["final_mark"])
        self.assertEqual(published["committed_at"], full["attempts"][0]["result_published_at"])
        self.assertEqual([], filtered["attempts"])
        self.assertEqual(full["academic_periods"], filtered["academic_periods"])
        period = filtered["academic_periods"][0]
        self.assertEqual(timestamp, period["computed_at"])
        self.assertEqual(["مقرر دون علامة"], period["unattempted"])
        self.assertEqual([{"name": published["name"], "count": 1, "assisted": False}], period["course_attempts"])

    def test_results_pages_keep_full_summary_and_pending_visibility(self):
        self.seed()
        self.observe("paged-results", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 78), self.row(2, 99)]))
        scope = one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))
        second_session = insert("exam_sessions", {"academic_year_id": self.year, "label": "الثانية",
                                "official_order": 2}, returning="id")
        slot = {**scope, "academic_year_id": self.year, "exam_session_id": second_session}
        insert("assessment_slots", slot)
        pending = insert("publication_scopes", {**slot, "state": "pending"}, returning="id")
        enrollment = {"source_ref": "synthetic-pending-page", "assessments": [{"scope_id": pending, "exam_numbers": ["1"]}]}
        import_enrollments(enrollment, digest(encoded(enrollment)))
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "Fixture",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        insert("academic_account_links", {"account_id": account, "academic_record_id": self.records[1], "evidence_ref": "fixture"})
        token = _new_session(account)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()
        url = "/api/v1/student/results"
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True}):
            self.assertEqual(50, self.client.get(url, **headers).json()["pagination"]["page_size"])
            with patch("apps.mvp.academic.RESULTS_PAGE_SIZE", 1):
                first = self.client.get(url, **headers).json()
                second = self.client.get(url, {"page": 2, "course_id": scope["course_id"]}, **headers).json()
                self.assertEqual([78], [item["final_mark"] for item in first["attempts"]])
                self.assertEqual([], first["pending"])
                self.assertEqual([], second["attempts"])
                self.assertEqual([pending], [item["scope_id"] for item in second["pending"]])
                self.assertEqual(2, first["pagination"]["next"])
                self.assertEqual(1, second["pagination"]["previous"])
                self.assertIsNone(second["pagination"]["next"])
                for key in ("summary", "progress", "evaluation", "academic_periods"):
                    self.assertEqual(first[key], second[key])
                self.assertEqual({"highest": 78, "lowest": 78}, second["summary"])
                self.assertEqual(422, self.client.get(url, {"page": 0}, **headers).status_code)
                self.assertContains(self.client.get("/"), 'href="?page=2#marks-title"')
                self.assertContains(self.client.get("/?page=2"), 'href="?page=1#marks-title"')
                self.assertContains(self.client.get("/report"), "78")

    def test_snapshot_reconciles_pending_roster_and_preserves_committed_grades(self):
        self.seed()
        self.observe("enrollment-source", 1)
        job = self.prepare()
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "Fixture",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        insert("academic_account_links", {"account_id": account, "academic_record_id": self.records[2], "evidence_ref": "fixture"})

        def apply(numbers, *, version=None, extra=()):
            assessment = {"scope_id": self.scope, "exam_numbers": numbers}
            if version is not None:
                assessment["snapshot_version"] = version
            document = {"source_ref": f"synthetic-enrollment-{version}", "assessments": [assessment, *extra]}
            return import_enrollments(document, digest(encoded(document)))

        def enrolled():
            return [row["academic_record_id"] for row in query("""
                SELECT academic_record_id FROM faheem_mvp.assessment_enrollments WHERE scope_id=%s ORDER BY academic_record_id
            """, (self.scope,))]

        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True}):
            self.assertEqual(2, apply(["1", "2"]))
            self.assertEqual([self.scope], [item["scope_id"] for item in student_results(account)["pending"]])
            self.assertEqual(2, apply(["1", "3"], version=1))
            self.assertEqual([self.records[1], self.records[3]], enrolled())
            self.assertEqual([], student_results(account)["pending"])
            self.assertEqual(0, apply(["3", "1"], version=1))
            self.assertEqual("published", self.finish(job, [self.row(3, 78)]))
            self.assertEqual(2, apply([], version=2))
            self.assertEqual(0, apply(["1", "3"], version=1))
            self.assertEqual([], enrolled())
            self.assertEqual(78, self.grades()[0]["final_mark"])
        self.assertEqual(3, self.events("AssessmentEnrollmentUpdated"))
        with self.assertRaisesMessage(Rejected, "ENROLLMENT_SNAPSHOT_CONFLICT"):
            apply(["2"], version=1)
        with self.assertRaisesMessage(Rejected, "ENROLLMENT_SNAPSHOT_REQUIRED"):
            apply(["1"])
        with self.assertRaisesMessage(Rejected, "ENROLLMENT_SNAPSHOT_VERSION_GAP"):
            apply(["1"], version=4)
        with self.assertRaisesMessage(Rejected, "ENROLLMENT_IDENTITY_UNVERIFIED"):
            apply(["999"], version=3)
        with self.assertRaises(Rejected):
            apply(["1"], version=3, extra=[{"scope_id": self.scope + 1_000_000, "exam_numbers": ["1"], "snapshot_version": 1}])
        self.assertEqual([], enrolled())
        self.assertEqual([{"version": 1, "student_count": 2}, {"version": 2, "student_count": 0}], query("""
            SELECT version,student_count FROM faheem_mvp.assessment_enrollment_snapshots WHERE scope_id=%s ORDER BY version
        """, (self.scope,)))

    def test_reference_roster_and_enrollment_dry_run_previews_do_not_mutate_db(self):
        import json
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from django.core.management import call_command

        catalogue = {
            "authority_ref": "preview-curriculum",
            "departments": [{"code": "COMMON", "name": "مشترك"}],
            "calendar": [{"start_year": 2025, "sessions": [{"order": 1, "name": "الأولى"}]}],
            "courses": [
                {"code": "PV-1", "name": "مادة صالحة", "study_year": 1, "semester": 1,
                 "departments": ["COMMON"], "aliases": [], "offerings": [{"year": 2025, "sessions": [1]}]},
                {"code": "PV-BAD-DEPT", "name": "مادة بلا قسم", "study_year": 1, "semester": 1,
                 "departments": ["UNKNOWN"], "aliases": [], "offerings": [{"year": 2025, "sessions": [1]}]},
            ],
        }
        cat_preview = preview_catalogue(catalogue, digest(encoded(catalogue)))
        self.assertTrue(cat_preview["dry_run"])
        self.assertFalse(cat_preview["ready"])
        self.assertEqual(2, cat_preview["submitted"])
        self.assertEqual(1, cat_preview["accepted"])
        self.assertEqual(1, cat_preview["unmatched"])
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.courses WHERE code LIKE %s", ("PV-%",))["total"])

        catalogue["courses"].pop()
        import_catalogue(catalogue, digest(encoded(catalogue)))
        scope = one("""
            SELECT s.id FROM faheem_mvp.publication_scopes s
            JOIN faheem_mvp.courses c ON c.id=s.course_id WHERE c.code='PV-1'
        """)["id"]

        roster = {
            "start_year": 2025,
            "source_ref": "preview-roster",
            "students": [
                {"university_id": "U-OK", "official_name": "طالب موثوق", "exam_number": "90001"},
                {"university_id": "U-BAD-DEPT", "official_name": "طالب بقسم مفقود", "exam_number": "90002", "department_code": "MISSING"},
                {"university_id": "U-OK", "official_name": "مكرر", "exam_number": "90003"},
            ],
        }
        roster_preview = preview_roster(roster, digest(encoded(roster)))
        self.assertTrue(roster_preview["dry_run"])
        self.assertFalse(roster_preview["ready"])
        self.assertEqual(3, roster_preview["submitted"])
        self.assertEqual(1, roster_preview["accepted"])
        self.assertEqual(1, roster_preview["rejected"])
        self.assertEqual(1, roster_preview["unmatched"])
        for item in roster_preview["review_items"]:
            self.assertNotIn("طالب", str(item))
            self.assertNotIn("9000", str(item))
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.academic_records WHERE university_id='U-OK'")["total"])

        valid_roster = {"start_year": 2025, "source_ref": "preview-roster", "students": [roster["students"][0]]}
        import_roster(valid_roster, digest(encoded(valid_roster)))
        enroll_doc = {"source_ref": "preview-enroll", "assessments": [{"scope_id": scope, "snapshot_version": 1, "exam_numbers": ["90001", "99999"]}]}
        enroll_preview = preview_enrollments(enroll_doc, digest(encoded(enroll_doc)))
        self.assertFalse(enroll_preview["ready"])
        self.assertEqual(2, enroll_preview["submitted"])
        self.assertEqual(1, enroll_preview["accepted"])
        self.assertEqual(1, enroll_preview["unmatched"])
        self.assertEqual(1, enroll_preview["would_add"])
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.assessment_enrollments WHERE scope_id=%s", (scope,))["total"])

        with TemporaryDirectory() as directory:
            file_path = Path(directory) / "roster.json"
            file_path.write_text(json.dumps(valid_roster), encoding="utf-8")
            output = StringIO()
            call_command("mvp", "roster-import", str(file_path), "--dry-run", stdout=output)
            cli_data = json.loads(output.getvalue())
            self.assertTrue(cli_data["dry_run"])
            self.assertTrue(cli_data["ready"])

    def test_stale_refresh_fence_preserves_newer_invalidation_and_telegram_mirrors_updating_freshness(self):
        self.seed()
        insert("departments", {"code": "TEST", "name": "قسم تجريبي"})
        insert("curriculum_courses", {"course_id": one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["course_id"],
                                      "department_code": "TEST", "semester": 1, "evidence_ref": "test-curriculum"})
        execute("UPDATE faheem_mvp.academic_records SET department_code='TEST' WHERE id=%s", (self.records[1],))
        self.observe("initial-eval", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 75)]))
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True, "policy_activation": True, "open_academic_year": 2025}):
            from .. import academic
            insert("telegram_admins", {"telegram_id": 42, "role": "super_admin", "scopes": json_value([])})
            policy = academic.stage_policy({"version": "v-stale-fence", "authority_ref": "test-auth", "first_year": 2025,
                                            "last_year": 2025, "rules": {"pass_mark": 60, "eligible_session_orders": [1],
                                            "include_missing_attempts": False, "promotion_limit": 4, "assistance": []}})
            academic.activate_policy(policy, 42, "test-auth")
            invalidate(self.records[1])
            refresh_evaluation(self.records[1])
            account = insert("student_accounts", {"phone": "0912345689", "display_name": "Freshness",
                             "phone_evidence_ref": "proof", "password_hash": "unused"}, returning="id")
            insert("academic_account_links", {"account_id": account, "academic_record_id": self.records[1], "evidence_ref": "ok"})
            insert("telegram_bindings", {"account_id": account, "telegram_id": 515})

            # Simulate newer invalidation racing an older worker: SQL fence prevents clearing newer input_revision.
            self.observe("corr-eval", 2)
            corr_job = self.prepare()
            execute("UPDATE faheem_mvp.processing_jobs SET state='extracting' WHERE id=%s", (corr_job["id"],))
            invalidate(self.records[1])
            rev_state = one("SELECT input_revision,computed_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s",
                            (self.records[1],))
            self.assertGreater(rev_state["input_revision"], rev_state["computed_revision"])

            # Verify publication_activity recognizes 'extracting' and Telegram /results mirrors pending prior evaluation timestamp.
            res_web = student_results(account)
            self.assertEqual("updating", res_web["attempts"][0]["phase"])
            self.assertEqual("pending", res_web["evaluation"]["state"])
            self.assertEqual("75.00", res_web["evaluation"]["previous_result"]["cumulative"])
            reply = telegram.command(515, "/results")
            self.assertIn("قيد التحديث", reply)
            self.assertIn("المعدل التراكمي السابق 75.00%", reply)

            # Force stale input_revision inside WHERE check manually to confirm older write cannot match newer input_revision.
            updated = execute("""
                UPDATE faheem_mvp.derived_academic_states d SET computed_revision=%s
                WHERE d.academic_record_id=%s AND d.input_revision=%s
            """, (rev_state["computed_revision"], self.records[1], rev_state["computed_revision"]))
            self.assertEqual(0, updated)
            refresh_evaluation(self.records[1])
            refreshed = one("SELECT input_revision,computed_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s",
                            (self.records[1],))
            self.assertEqual(refreshed["input_revision"], refreshed["computed_revision"])


@skipUnless(connection.vendor == "postgresql", "S06 academic governance requires PostgreSQL")
class S06GovernanceAndEvaluationTest(PublicationFixture, TestCase):
    def setUp(self):
        insert("departments", {"code": "CS", "name": "هندسة البرمجيات"})
        insert("departments", {"code": "NET", "name": "الشبكات"})
        self.years = {}
        self.sessions = {}
        for start in (2023, 2024, 2025, 2026):
            yid = insert("academic_years", {"start_year": start, "label": f"{start}-{start + 1}"}, returning="id")
            self.years[start] = yid
            self.sessions[start] = insert("exam_sessions", {"academic_year_id": yid, "label": "الأولى",
                                                            "official_order": 1}, returning="id")
        self.courses = []
        for idx in range(1, 9):
            study_yr = 1 if idx <= 6 else (2 if idx == 7 else 3)
            cid = insert("courses", {"code": f"S06-{idx}", "name": f"مقرر {idx}", "original_study_year_id": study_yr},
                         returning="id")
            insert("curriculum_courses", {"course_id": cid, "department_code": "CS", "semester": 1,
                                          "evidence_ref": "s06-curriculum"})
            self.courses.append(cid)

        self.scopes = {}
        self.revisions = {}
        for cid in self.courses:
            for start in (2024, 2025, 2026):
                yid = self.years[start]
                sid = self.sessions[start]
                insert("course_offerings", {"course_id": cid, "academic_year_id": yid})
                insert("assessment_slots", {"course_id": cid, "academic_year_id": yid, "exam_session_id": sid})
                scope_id = insert("publication_scopes", {"course_id": cid, "academic_year_id": yid, "exam_session_id": sid,
                                  "state": "published", "version": 1, "fingerprint": digest(f"{cid}:{start}"),
                                  "committed_at": "2025-10-01"}, returning="id")
                self.scopes[(cid, start)] = scope_id

        root_id = "s06-root"
        insert("faculty_roots", {"id": root_id, "academic_year_id": self.years[2025],
                                 "evidence_ref": "s06-root", "approved_at": "2025-01-01"})
        f_id = insert("drive_files", {"root_id": root_id, "provider_id": "s06-marks-pdf", "parent_id": root_id,
                                      "name": "marks.pdf", "availability": "available"}, returning="id")
        rev_id = insert("source_revisions", {"file_id": f_id, "digest": digest("s06-rev"), "byte_size": 120,
                                             "snapshot_ref": "00000000-0000-0000-0000-000000000601"}, returning="id")
        self.rev_id = rev_id
        for index, ((_, start), scope_id) in enumerate(self.scopes.items(), start=2):
            obs_i = insert("source_metadata_observations", {"file_id": f_id, "revision_id": rev_id,
                           "provider_version": index, "modified_at": "2025-10-01",
                           "created_at": "2025-09-01", "discovery_order": index}, returning="id")
            job_id = str(insert("processing_jobs", {"id": str(uuid4()), "scope_id": scope_id, "revision_id": rev_id,
                "observation_id": obs_i,
                "parser_profile_id": insert("parser_profiles", {"id": f"s06-p-{scope_id}", "schema": json_value({}),
                    "evidence_ref": "s06", "approved_at": "2025-01-01"}, returning="id"),
                "expected_version": 1, "state": "published"}, returning="id"))
            insert("publication_versions", {"scope_id": scope_id, "version": 1, "job_id": job_id,
                   "fingerprint": digest(f"{scope_id}:{start}"), "committed_at": "2025-10-01"})

        insert("telegram_admins", {"telegram_id": 42, "role": "super_admin", "scopes": json_value([])})
        self.record = insert("academic_records", {"university_id": "S06-STU-1", "official_name": "طالب سادس",
                             "normalized_name": "طالب سادس", "department_code": "CS", "provenance": "faculty"},
                             returning="id")
        for start in (2024, 2025, 2026):
            insert("yearly_exam_identities", {"academic_year_id": self.years[start], "exam_number": "101",
                   "academic_record_id": self.record, "evidence_ref": "s06-roster", "verified_at": "2025-01-01"})

    def _grade(self, cid, start, mark):
        scope_id = self.scopes[(cid, start)]
        insert("assessment_enrollments", {"scope_id": scope_id, "academic_record_id": self.record,
                                          "evidence_ref": "s06-enroll"}, ignore=True)
        insert("current_grades", {"scope_id": scope_id, "academic_record_id": self.record,
               "publication_version": 1, "final_mark": mark, "source_revision_id": self.rev_id,
               "source_row_ref": f"page:1/row:{cid}", "evidence_digest": digest(f"g:{cid}:{start}:{mark}")},
               ignore=True)

    def test_f17_at_fr_rec_12_year_only_promotion_override_preserves_y_minus_1_and_restores_y_plus_1_default(self):
        # Publish 5 failed + 1 passed in Y-1 (2024, Year 1), 1 Year-2 pass in Y (2025), 1 Year-3 pass in Y+1 (2026).
        for cid in self.courses[:5]:
            self._grade(cid, 2024, 45)
        self._grade(self.courses[5], 2024, 75)
        self._grade(self.courses[6], 2025, 80)
        self._grade(self.courses[7], 2026, 85)
        flags = {**settings.MVP_CONFIG, "policy_activation": True, "open_academic_year": 2025, "academic_reads": True}
        with self.settings(MVP_CONFIG=flags):
            for offset, start in enumerate((2024, 2025, 2026), start=1):
                confirm_year_end(self.record, self.years[start], offset, 42, f"s06-complete-{start}")

            # Blocked policy before activation.
            invalidate(self.record)
            refresh_evaluation(self.record)
            blocked_row = one("SELECT result FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s AND academic_year_id=%s",
                              (self.record, self.years[2025]))["result"]
            self.assertEqual("blocked", blocked_row["state"])
            self.assertEqual("POLICY_AUTHORITY_MISSING", blocked_row["blocking_reason"])

            policy_id = academic.stage_policy({
                "version": "policy-24-26",
                "first_year": 2024,
                "last_year": 2026,
                "authority_ref": "council-multiyear",
                "retroactive": True,
                "retroactivity_authority_ref": "retro-backfill-2024",
                "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                          "promotion_limit": 4, "assistance": []},
            }, actor=42)
            academic.activate_policy(policy_id, 42, "council-multiyear", retroactive_authority="retro-backfill-2024")
            operations.dispatch_events()

            before = {row["academic_year_id"]: row["result"] for row in query(
                "SELECT academic_year_id,result FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s",
                (self.record,))}
            self.assertEqual("fail", before[self.years[2024]]["promotion"])
            self.assertEqual("fail", before[self.years[2025]]["promotion"])
            self.assertEqual("fail", before[self.years[2026]]["promotion"])

            # Closed year (2024 < open_academic_year=2025) requires explicit retroactive authority.
            with self.assertRaisesMessage(Rejected, "RETROACTIVE_AUTHORITY_REQUIRED"):
                telegram.command(42, "/promotion_override 2024 6 RETRO_FAIL proof-2024")

            # Sign year-only promotion override in designated Academic Year Y (2025): 4 -> 6.
            msg = telegram.command(42, "/promotion_override 2025 6 YEAR_Y_LIMIT decree-2025-limit")
            self.assertIn("تعديل حد الحمل السنوي", msg)
            operations.dispatch_events()

            after = {row["academic_year_id"]: row["result"] for row in query(
                "SELECT academic_year_id,result FROM faheem_mvp.annual_academic_evaluations WHERE academic_record_id=%s",
                (self.record,))}
            # Y-1 reproduces prior historical outcome without Y override; Y becomes promoted; Y+1 restores default (4 -> fail).
            self.assertEqual("fail", after[self.years[2024]]["promotion"])
            self.assertEqual(4, after[self.years[2024]]["promotion_limit_used"])
            self.assertIsNone(after[self.years[2024]]["promotion_override"])

            self.assertEqual("promoted", after[self.years[2025]]["promotion"])
            self.assertEqual(6, after[self.years[2025]]["promotion_limit_used"])
            self.assertEqual(4, after[self.years[2025]]["promotion_limit_default"])
            self.assertEqual("decree-2025-limit", after[self.years[2025]]["promotion_override"]["evidence_ref"])
            self.assertEqual("policy-24-26", after[self.years[2025]]["policy_version"])

            self.assertEqual("fail", after[self.years[2026]]["promotion"])
            self.assertEqual(4, after[self.years[2026]]["promotion_limit_used"])
            self.assertIsNone(after[self.years[2026]]["promotion_override"])

            # Verify numeric official marks remain untouched.
            marks_2024 = [row["final_mark"] for row in query("""
                SELECT g.final_mark FROM faheem_mvp.current_grades g
                JOIN faheem_mvp.publication_scopes s ON s.id=g.scope_id
                WHERE g.academic_record_id=%s AND s.academic_year_id=%s
                ORDER BY s.course_id
            """, (self.record, self.years[2024]))]
            self.assertEqual([45, 45, 45, 45, 45, 75], marks_2024)

            # Separate per-course /carried_override remains independent on open year 2025.
            telegram.command(42, f"/carried_override {self.record} {self.years[2025]} {self.courses[0]} remove COURSE_EXEMPT proof-c0")
            operations.dispatch_events()
            after_course_ov = one("""
                SELECT result FROM faheem_mvp.annual_academic_evaluations
                WHERE academic_record_id=%s AND academic_year_id=%s
            """, (self.record, self.years[2025]))["result"]
            self.assertEqual(4, len(after_course_ov["carried_courses"]))
            self.assertEqual(1, one("""
                SELECT count(*) AS total FROM faheem_mvp.carried_course_overrides WHERE academic_record_id=%s
            """, (self.record,))["total"])

    def test_f17_cohort_scope_f18_channel_percentage_parity_and_br_gate_03_rankings(self):
        # 481 / 6 = 80.1666... -> 80.17% shared two-decimal presentation after exact division.
        for idx, mark in enumerate((80, 81, 80, 80, 80, 80)):
            self._grade(self.courses[idx], 2025, mark)

        # Historical policy out of window fails without retroactive flag; disjoint cohort policies coexist.
        flags = {**settings.MVP_CONFIG, "policy_activation": True, "open_academic_year": 2025,
                 "academic_reads": True, "ranking_approval": "s06-rank", "ranking_ties": "competition"}
        with self.settings(MVP_CONFIG=flags):
            confirm_year_end(self.record, self.years[2025], 1, 42, "s06-parity-complete")
            old_rules = {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                         "promotion_limit": 4, "assistance": []}
            old_id = academic.stage_policy({"version": "hist-no-retro", "first_year": 2023, "last_year": 2023,
                                            "authority_ref": "hist-auth", "rules": old_rules}, actor=42)
            with self.assertRaisesMessage(Rejected, "POLICY_OUT_OF_WINDOW"):
                academic.activate_policy(old_id, 42, "hist-auth")

            cs_id = academic.stage_policy({
                "version": "cs-2025", "first_year": 2025, "last_year": 2025, "authority_ref": "cs-auth",
                "departments": ["CS"], "study_years": [1], "precedence": 120,
                "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                          "promotion_limit": 4, "assistance": []},
            }, actor=42)
            net_id = academic.stage_policy({
                "version": "net-2025", "first_year": 2025, "last_year": 2025, "authority_ref": "net-auth",
                "departments": ["NET"], "study_years": [1], "precedence": 120,
                "rules": {"pass_mark": 50, "eligible_session_orders": [1], "include_missing_attempts": False,
                          "promotion_limit": 4, "assistance": []},
            }, actor=42)
            academic.activate_policy(cs_id, 42, "cs-auth")
            academic.activate_policy(net_id, 42, "net-auth")
            invalidate(self.record)
            refresh_evaluation(self.record)

            # Bind student account to verify API, Web, PDF HTML, and Telegram parity (511/7 = 73.00 -> use 80,81,80=80.33 via subset).
            # Check derived state and BR-GATE-03 ranking board inputs.
            account = insert("student_accounts", {"phone": "0912345606", "display_name": "Parity Student",
                             "phone_evidence_ref": "s06-phone", "password_hash": "unused"}, returning="id")
            insert("academic_account_links", {"account_id": account, "academic_record_id": self.record, "evidence_ref": "s06-link"})
            insert("telegram_bindings", {"account_id": account, "telegram_id": 606})
            token = _new_session(account)
            session = self.client.session
            session["student_token"] = token
            session.save()

            api_res = self.client.get("/api/v1/student/results", HTTP_AUTHORIZATION=f"Bearer {token}").json()
            expected_pct = api_res["evaluation"]["result"]["cumulative_percentage"]
            self.assertEqual("80.17%", expected_pct)
            self.assertEqual([self.rev_id], api_res["evaluation"]["result"]["source_revisions"])
            self.assertEqual("cs-2025", api_res["evaluation"]["result"]["policy_version"])

            web_html = self.client.get("/").content.decode()
            pdf_html = report_html({"record": api_res["record"], "attempts": api_res["attempts"],
                                    "progress": api_res["progress"], "academic_periods": api_res["academic_periods"],
                                    "evaluation": api_res["evaluation"]})
            tg_eval = telegram.command(606, "/evaluation")
            tg_prog = telegram.command(606, "/progress")
            for channel in (web_html, pdf_html, tg_eval, tg_prog):
                self.assertIn(expected_pct, channel)

            board = academic.ranking_board("overall", "")
            self.assertEqual("ready", board["state"])
            self.assertEqual(["cs-2025"], board["eligibility_inputs"]["policy_versions"])
            self.assertEqual([self.rev_id], board["eligibility_inputs"]["source_revisions"])
            self.assertTrue(board["eligibility_inputs"]["provenance_digest"])

            cohort = academic.ranking_board("study_year", "1/2025")
            self.assertEqual(["cs-2025"], cohort["policy_versions"])
            self.assertEqual([self.rev_id], cohort["eligibility_inputs"]["source_revisions"])

    def test_s07_extrema_progress_filters_and_rtl_error_surfaces(self):
        for cid, mark in zip(self.courses[:6], (85, 65, 70, 72, 74, 76)):
            self._grade(cid, 2025, mark)
        self._grade(self.courses[6], 2025, 45)
        flags = {**settings.MVP_CONFIG, "academic_reads": True, "policy_activation": True,
                 "open_academic_year": 2025, "record_directory_approval": ""}
        with self.settings(MVP_CONFIG=flags):
            policy_id = academic.stage_policy({
                "version": "s07-2025", "first_year": 2025, "last_year": 2025, "authority_ref": "s07-auth",
                "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                          "promotion_limit": 4, "assistance": []},
            }, actor=42)
            academic.activate_policy(policy_id, 42, "s07-auth")
            confirm_year_end(self.record, self.years[2025], 1, 42, "s07-year-end")
            invalidate(self.record)
            refresh_evaluation(self.record)

            course0_name = one("SELECT name FROM faheem_mvp.courses WHERE id=%s", (self.courses[0],))["name"]
            course6_name = one("SELECT name FROM faheem_mvp.courses WHERE id=%s", (self.courses[6],))["name"]

            account = insert(
                "student_accounts",
                {"phone": "0912345607", "display_name": "S07 Student", "phone_evidence_ref": "s07-phone", "password_hash": "unused"},
                returning="id",
            )
            insert("academic_account_links", {"account_id": account, "academic_record_id": self.record, "evidence_ref": "s07-link"})
            insert("telegram_bindings", {"account_id": account, "telegram_id": 607})
            token = _new_session(account)
            session = self.client.session
            session["student_token"] = token
            session.save()

            res = academic.student_results(account)
            self.assertEqual(6, res["progress"][-1]["passed_courses"])
            self.assertEqual(1, res["progress"][-1]["carried_courses"])
            extrema_by_year = {row["study_year"]: row for row in res["study_year_extrema"]}
            self.assertEqual(85, extrema_by_year[1]["highest"]["mark"])
            self.assertEqual(65, extrema_by_year[1]["lowest"]["mark"])
            self.assertEqual(45, extrema_by_year[2]["lowest"]["mark"])

            filtered_web = self.client.get("/", {"course_id": str(self.courses[6]), "academic_year_id": str(self.years[2025])})
            self.assertEqual(200, filtered_web.status_code)
            filtered_html = filtered_web.content.decode()
            self.assertIn(course6_name, filtered_html)
            self.assertNotIn(course0_name, filtered_html.split('class="period"')[1].split("</section>")[0])

            prog_html = self.client.get("/").content.decode()
            self.assertIn("visually-hidden", prog_html)
            self.assertIn("ناجح", prog_html)
            self.assertIn("محمول", prog_html)

            tg_filtered = telegram.command(607, f"/results course={self.courses[6]} year={self.years[2025]}")
            self.assertIn(course6_name, tg_filtered)
            self.assertNotIn(course0_name, tg_filtered)
            self.assertIn("السنة 2", tg_filtered)
            tg_prog = telegram.command(607, "/progress")
            self.assertIn("المقررات", tg_prog)
            self.assertIn("محمول", tg_prog)

            pdf_html = report_html(
                {
                    "record": res["record"],
                    "attempts": res["attempts"],
                    "progress": res["progress"],
                    "academic_periods": res["academic_periods"],
                    "evaluation": res["evaluation"],
                    "study_year_extrema": res["study_year_extrema"],
                }
            )
            self.assertIn("أعلى وأدنى علامة حسب السنة الدراسية", pdf_html)
            self.assertIn("45", pdf_html)

            err_403 = self.client.post("/record-search", {"scope": "directory", "name": "طالب"})
            self.assertEqual(403, err_403.status_code)
            self.assertIn("ليس لديك صلاحية للوصول إلى هذا الإجراء أو الصفحة", err_403.content.decode())

    def test_u12_signed_decree_text_dry_run_stage_policy_and_worked_cases_cli(self):
        import json
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from django.core.management import call_command
        from django.core.management.base import CommandError

        signed_policy = {
            "version": "u12-decree-167-2026",
            "first_year": 2025,
            "last_year": 2025,
            "authority_ref": "decree-167-2026",
            "citation": "Decree 167/2026",
            "decree_text": "قرار مجلس الكلية رقم 167/2026 بشأن مساعدة مادتين بعلامة 59 لقسم CS فقط في عام 2025.",
            "precedence": 200,
            "rules": {
                "pass_mark": 60,
                "eligible_session_orders": [1, 2],
                "include_missing_attempts": False,
                "absent_handling": "exclude",
                "promotion_limit": 4,
                "assistance": [
                    {
                        "outstanding": 9,
                        "candidate_mark": 59,
                        "courses": 2,
                        "scope": "exceptional",
                        "first_year": 2025,
                        "last_year": 2025,
                        "departments": ["CS"],
                        "authority_ref": "decree-167-2026",
                        "decree_clause": "المادة 2/أ - مساعدة استثنائية لقسم CS لعام 2025",
                    }
                ],
                "graduation": {"final_study_year": 5, "departments": ["CS"], "authority_ref": "grad-rule"},
            },
        }
        flags = {**settings.MVP_CONFIG, "policy_activation": True, "open_academic_year": 2025, "academic_reads": True}
        with TemporaryDirectory() as tmp, self.settings(MVP_CONFIG=flags):
            policy_path = Path(tmp) / "policy.json"
            policy_path.write_text(json.dumps(signed_policy), encoding="utf-8")
            dry_out = StringIO()
            call_command("mvp", "stage-policy", str(policy_path), "--dry-run", stdout=dry_out)
            dry_result = json.loads(dry_out.getvalue())
            self.assertTrue(dry_result["dry_run"])
            self.assertTrue(dry_result["has_decree_text"])
            self.assertFalse(dry_result["requires_retroactivity_authority"])
            self.assertIsNone(one("SELECT id FROM faheem_mvp.academic_policies WHERE version=%s",
                                  ("u12-decree-167-2026",)))

            stage_out = StringIO()
            call_command("mvp", "stage-policy", str(policy_path), stdout=stage_out)
            policy_id = stage_out.getvalue().strip()
            preview = academic.policy_preview(policy_id)
            self.assertEqual(signed_policy["decree_text"], preview["decree_text"])
            academic.activate_policy(policy_id, 42, "decree-167-2026")
            confirm_year_end(self.record, self.years[2025], 1, 42, "u12-year-end")
            invalidate(self.record)
            refresh_evaluation(self.record)
            stored_eval = one("""
                SELECT result FROM faheem_mvp.annual_academic_evaluations
                WHERE academic_record_id=%s AND academic_year_id=%s
            """, (self.record, self.years[2025]))["result"]
            self.assertEqual(signed_policy["decree_text"], stored_eval["policy_decree_text"])

            rows_9 = (
                [{"course_id": idx, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 59}
                 for idx in range(1, 3)]
                + [{"course_id": idx, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 40}
                   for idx in range(3, 10)]
                + [{"course_id": 10, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 80}]
            )
            cases_payload = {
                "policy_version": "u12-decree-167-2026",
                "cases": [
                    {
                        "case_id": "cs-2025-decree-assisted",
                        "department": "CS",
                        "study_year": 4,
                        "academic_start_year": 2025,
                        "complete": True,
                        "curriculum": list(range(1, 11)),
                        "attempts": rows_9,
                        "expected": {
                            "state": "evaluated",
                            "academic_outcome": "failed",
                            "assistance_status": "applied_exceptional",
                            "assistance_authority": "decree-167-2026",
                            "carried_courses": [3, 4, 5, 6, 7, 8, 9],
                        },
                    },
                    {
                        "case_id": "net-2025-out-of-scope",
                        "department": "NET",
                        "study_year": 4,
                        "academic_start_year": 2025,
                        "complete": True,
                        "curriculum": list(range(1, 11)),
                        "attempts": rows_9,
                        "expected": {
                            "state": "evaluated",
                            "academic_outcome": "failed",
                            "assistance_status": "not_applicable",
                            "carried_courses": [1, 2, 3, 4, 5, 6, 7, 8, 9],
                        },
                    },
                    {
                        "case_id": "cs-2024-missing-authority",
                        "department": "CS",
                        "study_year": 4,
                        "academic_start_year": 2024,
                        "complete": True,
                        "curriculum": [1],
                        "attempts": [{"course_id": 1, "study_year": 4, "start_year": 2024, "official_order": 1, "final_mark": 70}],
                        "expected": {
                            "state": "blocked",
                            "blocking_reason": "POLICY_AUTHORITY_MISSING",
                        },
                    },
                    {
                        "case_id": "cs-2025-incomplete-pending",
                        "department": "CS",
                        "study_year": 4,
                        "academic_start_year": 2025,
                        "complete": False,
                        "curriculum": [1],
                        "attempts": [{"course_id": 1, "study_year": 4, "start_year": 2025, "official_order": 1, "final_mark": 75}],
                        "expected": {
                            "state": "pending",
                            "readiness_state": "pending",
                            "annual": {"4": "75.00"},
                        },
                    },
                ],
            }
            cases_path = Path(tmp) / "worked-cases.json"
            cases_path.write_text(json.dumps(cases_payload), encoding="utf-8")
            verify_out = StringIO()
            call_command("mvp", "verify-worked-cases", str(cases_path), stdout=verify_out)
            verified = json.loads(verify_out.getvalue())
            self.assertTrue(verified["matched"])
            self.assertEqual(4, verified["cases_passed"])
            self.assertTrue(verified["has_decree_text"])

            cases_payload["cases"][0]["expected"]["academic_outcome"] = "passed"
            cases_path.write_text(json.dumps(cases_payload), encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("mvp", "verify-worked-cases", str(cases_path), stdout=StringIO())

    def test_fr_rec_10_progress_chart_chronological_series_svg_pdf_and_telegram(self):
        # Publish marks across 2024 (avg 65.00%) and 2025 (avg 80.00%, delta +15.00%) to verify multi-year chart.
        for cid, mark in zip(self.courses[:2], (60, 70)):
            self._grade(cid, 2024, mark)
        for cid, mark in zip(self.courses[2:4], (75, 85)):
            self._grade(cid, 2025, mark)

        flags = {**settings.MVP_CONFIG, "academic_reads": True}
        with self.settings(MVP_CONFIG=flags):
            account = insert(
                "student_accounts",
                {"phone": "0912345610", "display_name": "Progress Chart Student",
                 "phone_evidence_ref": "fr-rec-10-phone", "password_hash": "unused"},
                returning="id",
            )
            insert("academic_account_links", {
                "account_id": account, "academic_record_id": self.record, "evidence_ref": "fr-rec-10-link",
            })
            insert("telegram_bindings", {"account_id": account, "telegram_id": 610})
            token = _new_session(account)
            session = self.client.session
            session["student_token"] = token
            session.save()

            # 1) REST API returns chronologically ordered series with signed delta and start_year.
            api_res = self.client.get("/api/v1/student/results", HTTP_AUTHORIZATION=f"Bearer {token}").json()
            progress = api_res["progress"]
            self.assertEqual(["2024-2025", "2025-2026"], [pt["year"] for pt in progress])
            self.assertEqual([2024, 2025], [pt["start_year"] for pt in progress])
            self.assertIsNone(progress[0]["delta"])
            self.assertEqual("+15.00", progress[1]["delta"])
            self.assertEqual("65.00%", progress[0]["percentage"])
            self.assertEqual("80.00%", progress[1]["percentage"])

            # 2) Web portal renders crisp inline SVG chart + polyline trend + expanded accessible summary table.
            web_html = self.client.get("/").content.decode()
            self.assertIn('class="progress-chart"', web_html)
            self.assertIn("<polyline", web_html)
            self.assertIn("65.00%", web_html)
            self.assertIn("80.00%", web_html)
            self.assertIn("+15.00%", web_html)
            self.assertIn("<th scope=\"col\">التغيّر</th>", web_html)

            # 3) PDF HTML template includes identical SVG progress chart & progression trend.
            pdf_markup = report_html({
                "record": api_res["record"],
                "attempts": api_res["attempts"],
                "progress": progress,
                "academic_periods": api_res["academic_periods"],
                "evaluation": api_res["evaluation"],
                "study_year_extrema": api_res["study_year_extrema"],
            })
            self.assertIn('class="progress-chart"', pdf_markup)
            self.assertIn("<polyline", pdf_markup)
            self.assertIn("+15.00%", pdf_markup)

            # 4) Telegram /progress renders Unicode bar chart with extrema and signed delta.
            tg_prog = telegram.command(610, "/progress")
            self.assertIn("65.00%", tg_prog)
            self.assertIn("80.00% (+15.00%)", tg_prog)
            self.assertIn("أعلى 85 · أدنى 75", tg_prog)
            self.assertIn("■■■■■■■■□□", tg_prog)

    def test_fr_rec_12_override_lifecycle_scoped_revocation_and_ledger_audit(self):
        # Publish 5 failed + 1 passed in 2025 on CS record (self.record) -> default promotion_limit=4 fails.
        for cid in self.courses[:5]:
            self._grade(cid, 2025, 45)
        self._grade(self.courses[5], 2025, 75)

        flags = {**settings.MVP_CONFIG, "policy_activation": True, "open_academic_year": 2025}
        with self.settings(MVP_CONFIG=flags):
            confirm_year_end(self.record, self.years[2025], 1, 42, "fr-rec-12-complete")
            policy_id = academic.stage_policy({
                "version": "fr-rec-12-2025",
                "first_year": 2025,
                "last_year": 2025,
                "authority_ref": "decree-167-base",
                "rules": {"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                          "promotion_limit": 4, "assistance": []},
            }, actor=42)
            academic.activate_policy(policy_id, 42, "decree-167-base")
            operations.dispatch_events()

            # 1) Unauthorized actor cannot set, inspect, or revoke overrides.
            for cmd in (
                "/promotion_override 2025 6 SCOPED_167 decree-167-sc depts=CS years=1",
                "/promotion_overrides 2025",
                f"/carried_overrides {self.record}",
            ):
                with self.assertRaises(Rejected):
                    telegram.command(999, cmd)

            # 2) Scoped /promotion_override via Telegram applies cleanly & shows up in /promotion_overrides.
            out_set = telegram.command(42, "/promotion_override 2025 6 SCOPED_167 decree-167-sc depts=CS years=1")
            self.assertIn("تم تسجيل تعديل حد الحمل السنوي", out_set)
            operations.dispatch_events()
            promoted = one("""
                SELECT result FROM faheem_mvp.annual_academic_evaluations
                WHERE academic_record_id=%s AND academic_year_id=%s
            """, (self.record, self.years[2025]))["result"]
            self.assertEqual("promoted", promoted["promotion"])
            self.assertEqual(6, promoted["promotion_override"]["override_limit"])
            self.assertEqual("decree-167-sc", promoted["promotion_override"]["evidence_ref"])

            listing = telegram.command(42, "/promotion_overrides 2025")
            self.assertIn("decree-167-sc", listing)
            self.assertIn("SCOPED_167", listing)
            ov_rows = academic.promotion_overrides(42, year=2025)
            self.assertEqual(["CS"], ov_rows[0]["departments"])
            self.assertEqual([1], ov_rows[0]["study_years"])
            ov_id = ov_rows[0]["id"]

            # 3) /revoke_promotion_override restores default limit=4 and invalidates cleanly.
            out_rev = telegram.command(42, f"/revoke_promotion_override {ov_id} REVOKE_TEST decree-167-rev")
            self.assertIn("تم إلغاء تعديل حد الحمل السنوي", out_rev)
            operations.dispatch_events()
            reverted = one("""
                SELECT result FROM faheem_mvp.annual_academic_evaluations
                WHERE academic_record_id=%s AND academic_year_id=%s
            """, (self.record, self.years[2025]))["result"]
            self.assertEqual("fail", reverted["promotion"])
            self.assertEqual(4, reverted["promotion_limit_used"])
            self.assertIsNone(reverted["promotion_override"])

            # 4) /carried_override accepts alphanumeric reason (DECREE_167_REVIEW), returns entry ID,
            #    preserves mark=45, handles no-op cleanly, and feeds redacted /carried_overrides ledger.
            cov_out = telegram.command(
                42, f"/carried_override {self.record} {self.years[2025]} {self.courses[0]} remove DECREE_167_REVIEW doc-167-c0"
            )
            self.assertIn("تم تسجيل التعديل (", cov_out)
            operations.dispatch_events()
            noop_out = telegram.command(
                42, f"/carried_override {self.record} {self.years[2025]} {self.courses[0]} remove DECREE_167_REVIEW doc-167-c0"
            )
            self.assertIn("لم تتغير حالة المقرر", noop_out)
            carried_ledger = telegram.command(42, f"/carried_overrides {self.record}")
            self.assertIn("DECREE_167_REVIEW", carried_ledger)
            self.assertIn("doc-167-c0", carried_ledger)
            mark_row = one("""
                SELECT g.final_mark FROM faheem_mvp.current_grades g
                WHERE g.academic_record_id=%s AND g.scope_id=%s
            """, (self.record, self.scopes[(self.courses[0], 2025)]))
            self.assertEqual(45, mark_row["final_mark"])

            # 5) Disabled policy_activation fails closed (503) rather than 403 on set_carried_override.
            with self.settings(MVP_CONFIG={**flags, "policy_activation": False}):
                with self.assertRaises(Rejected) as disabled:
                    academic.set_carried_override(42, self.record, self.years[2025], self.courses[1], False, "DECREE_167_REVIEW", "doc-disabled")
                self.assertEqual(503, disabled.exception.status)

    def test_fr_doc_03_report_html_pdf_and_telegram_chart_delivery(self):
        import json
        from types import SimpleNamespace
        from .. import reports

        self._grade(self.courses[0], 2024, 62)
        self._grade(self.courses[1], 2025, 88)
        flags = {**settings.MVP_CONFIG, "academic_reads": True, "pdf_renderer": "weasyprint", "telegram_token": "tg-token"}
        with self.settings(MVP_CONFIG=flags):
            account = insert(
                "student_accounts",
                {"phone": "0912345611", "display_name": "DOC03 Student",
                 "phone_evidence_ref": "fr-doc-03-phone", "password_hash": "unused"},
                returning="id",
            )
            insert("academic_account_links", {
                "account_id": account, "academic_record_id": self.record, "evidence_ref": "fr-doc-03-link",
            })
            insert("telegram_bindings", {"account_id": account, "telegram_id": 611})
            token = _new_session(account)
            session = self.client.session
            session["student_token"] = token
            session.save()

            # 1) HTML /report includes SVG namespace, BiDi-isolated labels, print-color-adjust, polyline chart, and summary table.
            html_resp = self.client.get("/report")
            self.assertEqual(200, html_resp.status_code)
            html_body = html_resp.content.decode()
            self.assertIn('xmlns="http://www.w3.org/2000/svg"', html_body)
            self.assertIn('class="progress-chart"', html_body)
            self.assertIn("direction: ltr; unicode-bidi: isolate;", html_body)
            self.assertIn("print-color-adjust: exact;", html_body)
            self.assertIn("<polyline", html_body)
            self.assertIn("+26.00%", html_body)

            # 2) GET /report?pdf=1 passes identical chart markup to pdf_renderer and serves application/pdf bytes.
            captured_html = []

            def fake_run(cmd, *, input=b"", **kwargs):
                captured_html.append(input.decode("utf-8"))
                return SimpleNamespace(stdout=b"%PDF-1.7\n%synthetic-chart-pdf\n")

            with patch("apps.mvp.web_urls.subprocess.run", side_effect=fake_run):
                pdf_resp = self.client.get("/report", {"pdf": "1"})
                self.assertEqual(200, pdf_resp.status_code)
                self.assertEqual("application/pdf", pdf_resp["Content-Type"])
                self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))
                self.assertEqual(1, len(captured_html))
                self.assertIn('xmlns="http://www.w3.org/2000/svg"', captured_html[0])
                self.assertIn("<polyline", captured_html[0])
                self.assertIn("62.00%", captured_html[0])
                self.assertIn("88.00%", captured_html[0])

                # 3) Single-course notice (?pdf=1 on scope) keeps single notice uncluttered (no multi-year progress chart).
                scope_id = self.scopes[(self.courses[1], 2025)]
                single_resp = self.client.get(f"/report/{scope_id}", {"pdf": "1"})
                self.assertEqual(200, single_resp.status_code)
                self.assertNotIn('class="progress-chart"', captured_html[1])

                # 4) Async Telegram transcript delivery renders SVG chart into queued PDF and marks report sent.
                queued = self.client.post(
                    "/api/v1/student/reports",
                    data=json.dumps({}),
                    content_type="application/json",
                    HTTP_AUTHORIZATION=f"Bearer {token}",
                )
                self.assertEqual(202, queued.status_code)
                report_id = queued.json()["id"]
                delivered = []

                def send_doc(chat_id, body):
                    delivered.append((chat_id, body))
                    return "sent"

                reports.process_reports(send_doc)
                self.assertEqual(1, len(delivered))
                self.assertEqual(611, delivered[0][0])
                self.assertTrue(delivered[0][1].startswith(b"%PDF-"))
                self.assertIn('class="progress-chart"', captured_html[2])
                self.assertIn("<polyline", captured_html[2])
                self.assertEqual("sent", reports.report_status(account, report_id)["state"])
