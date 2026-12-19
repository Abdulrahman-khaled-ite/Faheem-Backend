from unittest import skipUnless
from uuid import uuid4

from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.utils.timezone import now

from .. import academic, identity, operations, reference
from ..support import digest, encoded, execute, insert, json_value, one, query
from ..telegram import command
from .test_publication import PublicationFixture


@skipUnless(connection.vendor == "postgresql", "Honour boards require PostgreSQL")
class HonourBoardTest(PublicationFixture, TestCase):
    def setUp(self):
        self.seed()
        self.flags = {**settings.MVP_CONFIG, "academic_reads": True, "ranking_approval": "synthetic-ranking-review",
                      "ranking_ties": "competition"}
        self.enterContext(self.settings(MVP_CONFIG=self.flags))
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "Private account name",
                        "phone_evidence_ref": "synthetic", "password_hash": "unusable"}, returning="id")
        self.chat = 3210
        insert("telegram_bindings", {"account_id": account, "telegram_id": self.chat})
        token = identity._new_session(account)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()

    @staticmethod
    def _policy(year, version):
        return insert("academic_policies", {"id": uuid4(), "first_year": year, "last_year": year, "version": version,
            "rules": json_value({"pass_mark": 60, "eligible_session_orders": [1], "include_missing_attempts": False,
                                 "promotion_limit": 4, "assistance": []}),
            "authority_ref": "synthetic-policy-evidence", "activated_at": now()}, returning="id")

    def _period(self, record, year, level, mark, policy, *, revision=1, registered=True):
        if registered:
            insert("yearly_exam_identities", {"academic_year_id": year, "academic_record_id": record,
                "exam_number": str(1000 + record), "evidence_ref": "synthetic-roster", "verified_at": now()}, ignore=True)
        insert("year_end_inputs", {"academic_record_id": record, "academic_year_id": year, "study_year_id": level,
                                   "completeness_ref": "synthetic-year-end"})
        insert("annual_academic_evaluations", {"academic_record_id": record, "academic_year_id": year,
            "policy_id": policy, "input_revision": revision,
            "result": json_value({"state": "evaluated", "annual": {"4": mark}, "cumulative": mark})})

    def _state(self, record, mark, *, stale=False, policy_version="rules-2025"):
        insert("derived_academic_states", {"academic_record_id": record, "input_revision": 2 if stale else 1,
            "computed_revision": 1, "computed_at": now(), "result": json_value({"state": "evaluated",
                "cumulative": mark, "policy_version": policy_version})})

    def test_curriculum_import_invalidates_evaluations_and_rankings_until_the_worker_rebuilds(self):
        course = {"code": "SYNTH-MARKS", "name": self.context["course"], "study_year": 1, "semester": 1,
                  "departments": ["CS", "NET"], "aliases": [], "offerings": [{"year": 2025, "sessions": [1]}]}
        catalogue = {"authority_ref": "synthetic-curriculum", "courses": [course],
                     "departments": [{"code": "CS", "name": "البرمجيات"}, {"code": "NET", "name": "الشبكات"}],
                     "calendar": [{"start_year": 2025, "sessions": [{"order": 1, "name": self.context["session"]}]}]}
        reference.import_catalogue(catalogue, digest(encoded(catalogue)))
        self._policy(2025, "curriculum-policy")
        account = one("SELECT account_id FROM faheem_mvp.telegram_bindings WHERE telegram_id=%s", (self.chat,))["account_id"]
        insert("academic_account_links", {"account_id": account, "academic_record_id": self.records[1],
                                          "evidence_ref": "synthetic-linked-account"})
        for student, department in ((1, "CS"), (2, "NET")):
            record = self.records[student]
            execute("UPDATE faheem_mvp.academic_records SET department_code=%s WHERE id=%s", (department, record))
            insert("year_end_inputs", {"academic_record_id": record, "academic_year_id": self.year, "study_year_id": 1,
                                       "completeness_ref": "synthetic-year-end"})
        enrollment = {"source_ref": "synthetic-enrollment", "assessments": [{"scope_id": self.scope, "exam_numbers": ["1", "2"]}]}
        reference.import_enrollments(enrollment, digest(encoded(enrollment)))
        self.observe("catalogue-fixture", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 78), self.row(2, 72)]))
        operations.dispatch_events()

        def results():
            response = self.client.get("/api/v1/student/results", **self.auth)
            self.assertEqual(200, response.status_code)
            return response.json()

        def board():
            response = self.client.get("/api/v1/rankings", {"scope": "study_year", "key": "1/2025", "details": "true"}, **self.auth)
            self.assertEqual(200, response.status_code)
            return response.json()

        self.assertEqual("evaluated", results()["evaluation"]["result"]["state"])
        self.assertEqual(["78.00", "72.00"], [row["score"] for row in board()["items"]])
        catalogue["courses"].append({**course, "code": "CS-2", "name": "مختبر البرمجة", "departments": ["CS"], "offerings": []})
        reference.import_catalogue(catalogue, digest(encoded(catalogue)))
        reference.import_catalogue(catalogue, digest(encoded(catalogue)))
        course["aliases"] = ["برمجة"]
        reference.import_catalogue(catalogue, digest(encoded(catalogue)))
        events = query("SELECT payload FROM faheem_mvp.outbox_events WHERE type='AcademicCurriculumUpdated'")
        self.assertEqual([{"payload": {"record_ids": [self.records[1]]}}], events)
        stale = results()
        self.assertEqual("pending", stale["evaluation"]["state"])
        self.assertEqual("evaluated", stale["evaluation"]["previous_result"]["state"])
        self.assertTrue(stale["academic_periods"][0]["updating"])
        self.assertEqual("updating", board()["state"])
        self.assertEqual(["72.00"], [row["score"] for row in board()["items"]])
        operations.dispatch_events()
        operations.dispatch_events()
        rebuilt = results()
        self.assertEqual("current", rebuilt["evaluation"]["state"])
        self.assertEqual("pending", rebuilt["evaluation"]["result"]["state"])
        self.assertEqual(["مختبر البرمجة"], rebuilt["academic_periods"][0]["unattempted"])
        self.assertEqual((78, 1), (rebuilt["attempts"][0]["final_mark"], rebuilt["attempts"][0]["publication_version"]))
        self.assertEqual("ready", board()["state"])
        self.assertEqual(["72.00"], [row["score"] for row in board()["items"]])

    def test_year_and_department_boards_use_confirmed_cohorts_and_report_staleness(self):
        older = insert("academic_years", {"start_year": 2024, "label": "2024-2025"}, returning="id")
        earlier_policy = self._policy(2024, "rules-2024")
        current_policy = self._policy(2025, "rules-2025")
        insert("departments", {"code": "CS", "name": "هندسة البرمجيات"})
        insert("departments", {"code": "NET", "name": "الشبكات"})
        for row, department, study_year, mark in ((1, "CS", 4, "91.00"), (2, "CS", 4, "91.00"),
                (3, "CS", 5, "98.00"), (4, "NET", 4, "80.00"), (5, "CS", 4, "96.00")):
            record = self.records[row]
            execute("UPDATE faheem_mvp.academic_records SET department_code=%s WHERE id=%s", (department, record))
            self._period(record, self.year, study_year, mark, current_policy)
            self._state(record, mark, stale=row == 5)
        self._period(self.records[1], older, 4, "87.00", earlier_policy)
        self._period(self.records[2], older, 3, "100.00", earlier_policy)

        # A numeric projection alone does not make an unofficial or replaced record eligible.
        for name, provenance, replaced_by in (("Private provisional", "user_submitted", None),
                                              ("Merged old record", "faculty", self.records[1])):
            record = insert("academic_records", {"official_name": name, "normalized_name": name, "provenance": provenance,
                            "department_code": "CS", "replaced_by": replaced_by}, returning="id")
            self._period(record, self.year, 4, "100.00", current_policy)
            self._state(record, "100.00")
        unapproved = insert("academic_records", {"official_name": "Awaiting approved rules", "normalized_name": "pending policy",
                                                   "provenance": "faculty"}, returning="id")
        self._state(unapproved, "100.00", policy_version="draft-rules")
        self._period(unapproved, self.year, 4, "100.00", current_policy, registered=False)

        annual = academic.ranking_board("study_year", "4/2025")
        self.assertEqual("updating", annual["state"])
        self.assertEqual(["91.00", "91.00", "80.00"], [row["score"] for row in annual["items"]])
        self.assertEqual([1, 1, 3], [row["position"] for row in annual["items"]])
        self.assertEqual(["rules-2025"], annual["policy_versions"])
        self.assertEqual("2025-2026", annual["context"]["academic_year"])
        self.assertIsNotNone(annual["as_of"])
        historical = academic.ranking_board("study_year", "4/2024")
        self.assertEqual(["87.00"], [row["score"] for row in historical["items"]])
        self.assertEqual(["rules-2024"], historical["policy_versions"])
        self.assertEqual("ready", historical["state"])
        self.assertEqual(annual, academic.ranking_board("study_year", "٤"))
        department = academic.ranking_board("department", "CS/4/2025")
        self.assertEqual(["91.00", "91.00"], [row["score"] for row in department["items"]])
        self.assertEqual("هندسة البرمجيات", department["context"]["department"])
        self.assertTrue({row["participant"] for row in annual["items"]}.isdisjoint(
                        row["participant"] for row in department["items"]))
        self.assertEqual(["98.00", "91.00", "91.00", "80.00"],
                         [row["score"] for row in academic.ranking_board("overall", "")["items"]])

        api = {"scope": "department", "key": "CS/4/2025"}
        response = self.client.get("/api/v1/rankings", {**api, "details": "true"}, **self.auth)
        self.assertEqual(200, response.status_code)
        self.assertEqual("updating", response.json()["state"])
        legacy = self.client.get("/api/v1/rankings", api, **self.auth)
        self.assertEqual(response.json()["items"], legacy.json())
        self.assertEqual("updating", legacy.headers["X-Ranking-State"])
        web = self.client.get("/rankings", {"scope": "department", "department": "CS", "study_year": 4, "academic_year": 2025})
        self.assertContains(web, "هندسة البرمجيات")
        self.assertContains(web, "الترتيب قيد التحديث")
        self.assertContains(web, "rules-2025")
        reply = command(self.chat, "/rankings department CS/4/2025")
        self.assertIn("2025-2026", reply)
        self.assertIn("الترتيب قيد التحديث", reply)
        self.assertIn("rules-2025", reply)
        for channel in (web.content.decode(), reply, response.content.decode()):
            self.assertNotIn("طالب 1", channel)
            self.assertNotIn("0912345678", channel)
            self.assertNotIn("96.00", channel)
            self.assertNotIn("80.00", channel)

    def test_course_board_reports_pending_and_uses_only_committed_marks(self):
        self.observe("first-ranking", 1)
        first_job = self.prepare()
        awaiting = academic.ranking_board("course", str(self.scope))
        self.assertEqual("updating", awaiting["state"])
        self.assertEqual([], awaiting["items"])

        self.finish(first_job, [self.row(1, 75), self.row(2, 75), self.row(3, 55), self.row(4, None)])
        first = academic.ranking_board("course", str(self.scope))
        self.assertEqual([1, 1, 3], [row["position"] for row in first["items"]])
        self.assertEqual(["75.00", "75.00", "55.00"], [row["score"] for row in first["items"]])
        self.assertEqual(first, academic.ranking_board("course", f"000{self.scope}"))
        self.assertEqual(1, first["context"]["publication_version"])
        self.assertEqual("البرمجة", first["context"]["course"])

        self.observe("ranking-correction", 2)
        correction = self.prepare()
        updating = academic.ranking_board("course", str(self.scope))
        self.assertEqual("updating", updating["state"])
        self.assertEqual(first["items"], updating["items"])
        self.finish(correction, [self.row(1, 88), self.row(2, None)])
        corrected = academic.ranking_board("course", str(self.scope))
        self.assertEqual("ready", corrected["state"])
        self.assertEqual(2, corrected["context"]["publication_version"])
        self.assertEqual(["88.00", "75.00", "55.00"], [row["score"] for row in corrected["items"]])
        self.assertEqual([row["participant"] for row in first["items"]], [row["participant"] for row in corrected["items"]])

    def test_ranking_requires_access_and_an_approved_supported_tie_policy(self):
        with self.settings(MVP_CONFIG={**self.flags, "ranking_approval": ""}):
            self.assertEqual(503, self.client.get("/rankings").status_code)
            self.assertEqual(503, self.client.get("/api/v1/rankings", {"scope": "overall"}, **self.auth).status_code)
        with self.settings(MVP_CONFIG={**self.flags, "ranking_ties": "dense"}):
            self.assertEqual(503, self.client.get("/rankings").status_code)
        self.assertEqual(422, self.client.get("/rankings", {"scope": "department", "key": "CS/3/2025"}).status_code)
        self.client.logout()
        self.assertEqual(401, self.client.get("/rankings").status_code)
        self.assertEqual(401, self.client.get("/api/v1/rankings", {"scope": "overall"}).status_code)

    def test_overall_and_cohort_rankings_cap_at_50_entries_with_competition_ties(self):
        insert("departments", {"code": "CS", "name": "البرمجيات"}, ignore=True)
        insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, ignore=True)
        year_id = one("SELECT id FROM faheem_mvp.academic_years WHERE start_year=2025")["id"]
        level_id = 4
        policy_id = self._policy(2025, "rules-2025")

        for idx in range(1, 54):
            name = f"طالب شرف {idx:03d}"
            rec_id = insert(
                "academic_records",
                {
                    "university_id": f"HON-{idx:03d}",
                    "official_name": name,
                    "normalized_name": name,
                    "department_code": "CS",
                    "provenance": "faculty",
                },
                returning="id",
            )
            if idx <= 48:
                mark = 99.0 - (idx - 1) * 0.5
                stale = False
            elif idx <= 51:
                mark = 70.0
                stale = False
            elif idx == 52:
                mark = 69.0
                stale = False
            else:
                mark = 99.99
                stale = True
            self._period(rec_id, year_id, level_id, mark, policy_id)
            self._state(rec_id, mark, stale=stale)

        for scope, key in (("overall", ""), ("study_year", "4/2025")):
            board = academic.ranking_board(scope, key)
            self.assertEqual("updating", board["state"])
            self.assertEqual(50, len(board["items"]))
            self.assertEqual("99.00", board["items"][0]["score"])
            self.assertEqual(49, board["items"][48]["position"])
            self.assertEqual(49, board["items"][49]["position"])
            self.assertEqual("70.00", board["items"][48]["score"])
            self.assertEqual("70.00", board["items"][49]["score"])
            scores = [row["score"] for row in board["items"]]
            self.assertNotIn("99.99", scores)
            self.assertNotIn("69.00", scores)

        web_resp = self.client.get("/rankings", {"scope": "overall"})
        self.assertEqual(200, web_resp.status_code)
        self.assertIn("99.00%", web_resp.content.decode())
        tg_top = command(self.chat, "/rankings overall")
        self.assertIn("99.00", tg_top)

    def test_u13_board_policy_limits_cohorts_disclosure_and_shared_wording(self):
        insert("departments", {"code": "CS", "name": "هندسة البرمجيات"})
        policy_id = self._policy(2025, "u13-rules-2025")
        for row, level, mark in ((1, 3, "94.00"), (2, 3, "90.00"), (3, 3, "85.00")):
            record = self.records[row]
            execute("UPDATE faheem_mvp.academic_records SET department_code='CS' WHERE id=%s", (record,))
            insert("yearly_exam_identities", {"academic_year_id": self.year, "academic_record_id": record,
                "exam_number": str(2000 + row), "evidence_ref": "u13-roster", "verified_at": now()}, ignore=True)
            insert("year_end_inputs", {"academic_record_id": record, "academic_year_id": self.year, "study_year_id": level,
                                       "completeness_ref": "u13-year-end"})
            insert("annual_academic_evaluations", {"academic_record_id": record, "academic_year_id": self.year,
                "policy_id": policy_id, "input_revision": 1,
                "result": json_value({"state": "evaluated", "annual": {"3": mark}, "cumulative": mark})})
            self._state(record, mark, policy_version="u13-rules-2025")

        # Disclosure other than 'pseudonymous' fails closed across all channels.
        with self.settings(MVP_CONFIG={**self.flags, "ranking_disclosure": "full_names"}):
            self.assertEqual(503, self.client.get("/rankings", {"scope": "overall"}).status_code)
            self.assertEqual(503, self.client.get("/api/v1/rankings", {"scope": "overall"}, **self.auth).status_code)

        # Disabled board scope fails closed with 503 while enabled boards stay available.
        with self.settings(MVP_CONFIG={**self.flags, "ranking_boards": ["overall", "study_year", "department"]}):
            self.assertEqual(503, self.client.get("/rankings", {"scope": "course"}).status_code)
            self.assertEqual(503, self.client.get("/api/v1/rankings", {"scope": "course", "key": str(self.scope)}, **self.auth).status_code)
            self.assertEqual(200, self.client.get("/api/v1/rankings", {"scope": "overall"}, **self.auth).status_code)

        # Department cohort study years and top-list limit govern results & shared Arabic wording cleanly.
        u13_cfg = {
            **self.flags,
            "ranking_top_limit": 2,
            "ranking_department_years": [3, 4, 5],
            "ranking_disclosure": "pseudonymous",
        }
        with self.settings(MVP_CONFIG=u13_cfg):
            board = academic.ranking_board("department", "CS/3/2025")
            self.assertEqual("ready", board["state"])
            self.assertEqual("pseudonymous", board["disclosure"])
            self.assertEqual(2, board["limit"])
            self.assertEqual(3, board["total_eligible"])
            self.assertTrue(board["truncated"])
            self.assertEqual(["94.00", "90.00"], [item["score"] for item in board["items"]])
            wording = board["wording"]
            self.assertIn("2", wording["limit"])
            self.assertIn("3", wording["limit"])

            web = self.client.get("/rankings", {"scope": "department", "key": "CS/3/2025"}).content.decode()
            tg = command(self.chat, "/rankings department CS/3/2025")
            api = self.client.get("/api/v1/rankings", {"scope": "department", "key": "CS/3/2025", "details": "true"}, **self.auth).json()
            for channel_text in (web, tg):
                self.assertIn(wording["disclosure"], channel_text)
                self.assertIn(wording["freshness"], channel_text)
                self.assertIn(wording["limit"], channel_text)
                self.assertIn(wording["ties"], channel_text)
            self.assertEqual(wording, api["wording"])
