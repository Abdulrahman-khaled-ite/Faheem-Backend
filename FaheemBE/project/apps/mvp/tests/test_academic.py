from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase

from .. import operations
from ..academic import calculate, refresh_evaluation, refresh_evaluations, student_results
from ..identity import _new_session
from ..publication import invalidate
from ..reference import import_catalogue, import_enrollments, import_roster
from ..support import Rejected, digest, encoded, execute, insert, json_value, one, query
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
