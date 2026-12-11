from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.utils.timezone import now

from .. import content, identity, operations, storage
from ..support import Rejected, arabic_key, digest, execute, insert, json_value, one, query
from ..telegram import command


@skipUnless(connection.vendor == "postgresql", "Curated resources require PostgreSQL")
class CuratedResourcesTest(TestCase):
    def setUp(self):
        self.account = insert("student_accounts", {"phone": "0912345678", "display_name": "طالب تجريبي",
            "phone_evidence_ref": "synthetic", "password_hash": "unusable"}, returning="id")
        self.course = insert("courses", {"code": "ALGO", "name": "الخوارزميات", "original_study_year_id": 1}, returning="id")
        self.other = insert("courses", {"code": "DATA", "name": "قواعد البيانات", "original_study_year_id": 2}, returning="id")
        self.curator, self.operator, self.student_chat = 42, 60, 1101
        insert("telegram_admins", {"telegram_id": self.curator, "role": "admin", "scopes": json_value(["content"])})
        insert("telegram_admins", {"telegram_id": self.operator, "role": "admin", "scopes": json_value(["operations"])})
        insert("telegram_bindings", {"account_id": self.account, "telegram_id": self.student_chat})
        token = identity._new_session(self.account)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()
        self.flags = {**settings.MVP_CONFIG, "content_reads": True, "content_publication": True,
                      "software_hosts": ["downloads.example.invalid"]}
        self.enterContext(self.settings(MVP_CONFIG=self.flags, MVP_PUBLIC_URL="https://faheem.invalid"))

    def test_library_page_and_total_share_one_authentication_and_read(self):
        for number in range(28):
            insert("educational_materials", {"id": uuid4(), "course_id": self.course, "provider_id": f"fixture-{number}",
                "title": f"Synthetic lecture {number:02d}", "search_title": f"synthetic lecture {number:02d}",
                "source_class": "contribution", "category": "lecture", "rights_ref": "fixture",
                "attribution": "Synthetic Faculty", "digest": digest(str(number)), "byte_size": 1,
                "withdrawn_at": now() if number == 0 else None})
        route = "/api/v1/library"
        queue = Mock()
        queue.eval.return_value = 1
        flags = {**self.flags, "redis_read_rate_limits": True, "request_telemetry": False}
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.http._read_budget_connection", return_value=queue):
            with self.assertNumQueries(1):
                first = self.client.get(route, **self.auth)
            self.assertEqual(200, first.status_code)
            first = first.json()
            self.assertEqual((27, 2, 1, 25), (first["total"], first["last_page"], first["from"], first["to"]))
            self.assertEqual([f"Synthetic lecture {number:02d}" for number in range(1, 26)],
                             [item["title"] for item in first["data"]])
            second = self.client.get(route, {"page": 2}, **self.auth).json()
            self.assertEqual((27, 2, 26, 27), (second["total"], second["last_page"], second["from"], second["to"]))
            self.assertEqual(["Synthetic lecture 26", "Synthetic lecture 27"], [item["title"] for item in second["data"]])
            empty = self.client.get(route, {"page": 3}, **self.auth).json()
            self.assertEqual((27, 2, None, None, []), (empty["total"], empty["last_page"], empty["from"], empty["to"], empty["data"]))
            self.assertEqual(401, self.client.get(route, {"page": 0}).status_code)

    def test_software_curation_and_live_host_policy_apply_across_channels(self):
        url = "HTTPS://Downloads.Example.Invalid/tools?q=version"
        response = command(self.curator, f"/curate_software {self.course} {url} approval-01 "
                           "أداة الخوارزميات | دليل الإعداد | Linux | 4.1 | ذاكرة 4 غيغابايت")
        resource = response.rsplit(" ", 1)[-1]
        content.curate(self.curator, self.other, "software", "https://downloads.example.invalid/data",
                       "أداة قواعد البيانات", "approval-02")
        for invalid in ("http://downloads.example.invalid/tool", "https://other.example.invalid/tool",
                        "https://downloads.example.invalid:443/tool", "https://name@downloads.example.invalid/tool",
                        "https://downloads.example.invalid/tool\tname"):
            with self.subTest(url=invalid), self.assertRaises(Rejected):
                content.curate(self.curator, self.course, "software", invalid, "Unapproved", "approval-03")
        with self.assertRaises(Rejected):
            command(self.operator, f"/curate {self.course} software {url} approval-04 Wrong scope")
        with self.assertRaises(Rejected):
            command(self.operator, f"/curated {self.course}")
        with self.assertRaises(Rejected):
            content.withdraw_resource(self.operator, resource, "review-01")

        query_params = {"q": "أداة", "course_id": self.course}
        web = self.client.get("/library/software", query_params)
        self.assertContains(web, url)
        self.assertContains(web, "دليل الإعداد")
        self.assertContains(web, "Linux")
        self.assertNotContains(web, "أداة قواعد البيانات")
        results = self.client.get("/api/v1/library/software", query_params, **self.auth).json()
        self.assertEqual([resource], [row["id"] for row in results])
        self.assertEqual("downloads.example.invalid", results[0]["software_host"])
        self.assertEqual("4.1", results[0]["software_version"])
        telegram = command(self.student_chat, f"/software {self.course} | أداة")
        self.assertIn("Linux", telegram)
        self.assertIn("دليل الإعداد", telegram)
        self.assertNotIn("قواعد البيانات", telegram)
        self.assertIn(resource, command(self.curator, f"/curated {self.course}"))

        with self.settings(MVP_CONFIG={**self.flags, "software_hosts": []}):
            self.assertEqual([], self.client.get("/api/v1/library/software", **self.auth).json())
            self.assertNotContains(self.client.get("/library/software"), url)
            self.assertNotContains(self.client.get(f"/zanqa/{self.course}"), url)
            self.assertNotIn(url, command(self.student_chat, f"/software {self.course}"))
            self.assertIn("غير متاح للطلاب", command(self.curator, f"/curated {self.course}"))
            command(self.curator, f"/withdraw_resource {resource} review-02")
        self.assertEqual([], self.client.get("/api/v1/library/software", query_params, **self.auth).json())
        self.assertIn("مسحوب", command(self.curator, f"/curated {self.course}"))
        self.assertEqual({"actor_id": self.curator, "evidence_ref": "review-02"}, one("""
            SELECT actor_id,evidence_ref FROM faheem_mvp.security_audit
            WHERE action='course_resource_withdrawn' AND subject_ref=%s
        """, (resource,)))
        with self.settings(MVP_CONFIG={**self.flags, "software_hosts": ["2001:db8::1"]}):
            ipv6 = "https://[2001:db8::1]/download"
            content.curate(self.curator, self.course, "software", ipv6, "IPv6 fixture", "approval-05")
            rows = self.client.get("/api/v1/library/software", **self.auth).json()
            self.assertEqual([("2001:db8::1", ipv6)], [(row["software_host"], row["url"]) for row in rows])

    def test_software_filters_hidden_legacy_items_before_paging(self):
        execute("""
            INSERT INTO faheem_mvp.course_resources (id,course_id,kind,title,description,url,approved_at)
            SELECT gen_random_uuid(),%s,'software','A hidden ' || n,'legacy','https://other.example.invalid/install',now()
            FROM generate_series(1,110) n
            UNION ALL SELECT gen_random_uuid(),%s,'software','B software ' || lpad(n::text,3,'0'),
                CASE WHEN n=105 THEN %s ELSE 'Legacy approval' END,
                'https://downloads.example.invalid/install',now() FROM generate_series(1,105) n
        """, (self.course, self.course, "Use with 100% coverage"))
        url = "/api/v1/library/software"
        first = self.client.get(url, {"course_id": self.course}, **self.auth)
        second = self.client.get(url, {"course_id": self.course, "page": 2}, **self.auth)
        self.assertEqual(100, len(first.json()))
        self.assertIn(f"course_id={self.course}&page=2", first.headers["Link"])
        self.assertIn('rel="prev"', second.headers["Link"])
        self.assertEqual([f"B software {number}" for number in range(101, 106)], [row["title"] for row in second.json()])
        self.assertEqual(["B software 105"], [row["title"] for row in self.client.get(url, {"q": "100%"}, **self.auth).json()])
        self.assertContains(self.client.get("/library/software", {"page": 5}), "B software 105")
        reply = command(self.student_chat, f"/software {self.course} p27")
        self.assertIn("B software 105", reply)
        self.assertIn(f"/software {self.course} p26", reply)

    def test_zanqa_displays_only_current_materials_for_its_course_and_year(self):
        recent = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        older = insert("academic_years", {"start_year": 2024, "label": "2024-2025"}, returning="id")

        def material(course, year, name):
            return insert("educational_materials", {"id": uuid4(), "provider_id": str(uuid4()), "course_id": course,
                "category": "summary", "academic_year_id": year, "source_class": "contribution", "rights_ref": "synthetic",
                "attribution": "طالب مساهِم", "digest": digest(name), "byte_size": 100, "title": name,
                "search_title": arabic_key(name)}, returning="id")

        ready = material(self.course, recent, "ملخص الدورة الحالية")
        prior = material(self.course, older, "ملخص الدورة السابقة")
        foreign = material(self.other, recent, "مرجع من مقرر آخر")
        content.curate(self.curator, self.course, "zanqa", ready, "ملخص الدورة الحالية", "review-01")
        content.curate(self.curator, self.course, "zanqa", prior, "ملخص الدورة السابقة", "review-02")
        content.curate(self.curator, self.course, "software", "https://downloads.example.invalid/install",
                       "Tool for the course", "review-03")
        with self.assertRaises(Rejected):
            content.curate(self.curator, self.course, "zanqa", foreign, "مرجع من مقرر آخر", "review-04")
        insert("course_resources", {"id": uuid4(), "course_id": self.course, "material_id": foreign, "kind": "zanqa",
            "title": "مرجع من مقرر آخر", "description": "legacy", "approved_at": now()})

        web = f"/zanqa/{self.course}"
        api = f"/api/v1/courses/{self.course}/resources"
        self.assertContains(self.client.get(web), "ملخص الدورة السابقة")
        scoped = self.client.get(web, {"academic_year_id": recent})
        self.assertContains(scoped, f"/library/{ready}?preview=1")
        self.assertContains(scoped, "طالب مساهِم")
        self.assertNotContains(scoped, "ملخص الدورة السابقة")
        self.assertNotContains(scoped, "مرجع من مقرر آخر")
        items = self.client.get(api, {"academic_year_id": recent}, **self.auth).json()
        self.assertEqual({"Tool for the course", "ملخص الدورة الحالية"}, {item["title"] for item in items})
        self.assertEqual("2025-2026", next(item for item in items if item["kind"] == "zanqa")["academic_year"])
        telegram = command(self.student_chat, f"/zanqa {self.course} year={recent}")
        self.assertIn(f"https://faheem.invalid/library/{ready}?preview=1", telegram)
        self.assertNotIn("ملخص الدورة السابقة", telegram)
        self.assertNotIn("مرجع من مقرر آخر", telegram)

        execute("UPDATE faheem_mvp.educational_materials SET archived_at=now() WHERE id=%s", (ready,))
        self.assertNotContains(self.client.get(web), "ملخص الدورة الحالية")
        self.assertNotIn("ملخص الدورة الحالية", command(self.student_chat, f"/zanqa {self.course}"))


@skipUnless(connection.vendor == "postgresql", "Library and guide workflows require PostgreSQL")
class ContentTest(TestCase):
    def test_student_can_browse_eligible_library_branches_in_web_api_and_telegram(self):
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "synthetic", "password_hash": "unusable"}, returning="id")
        course = insert("courses", {"code": "TREE-ALGO", "name": "الخوارزميات", "original_study_year_id": 1}, returning="id")
        other = insert("courses", {"code": "TREE-HIDDEN", "name": "مقرر محجوب", "original_study_year_id": 2}, returning="id")
        older = insert("academic_years", {"start_year": 2024, "label": "2024-2025"}, returning="id")
        recent = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        payload = b"%PDF-synthetic"
        shared = {"source_class": "contribution", "rights_ref": "synthetic", "attribution": "synthetic",
                  "digest": digest(payload), "byte_size": len(payload)}
        archive = insert("educational_materials", {**shared, "id": uuid4(), "provider_id": "old",
            "course_id": course, "academic_year_id": older, "category": "lecture", "title": "محاضرة مؤرشفة",
            "search_title": "محاضره مورشفه", "archived_at": now()}, returning="id")
        insert("educational_materials", {**shared, "id": uuid4(), "provider_id": "current", "course_id": course,
            "academic_year_id": recent, "category": "slides", "title": "شرائح جديدة", "search_title": "شرايح جديده"})
        insert("educational_materials", {**shared, "id": uuid4(), "provider_id": "withdrawn", "course_id": other,
            "academic_year_id": older, "category": "lecture", "title": "مادة مسحوبة", "search_title": "ماده مسحوبه",
            "withdrawn_at": now()})
        insert("telegram_bindings", {"account_id": account, "telegram_id": 1101})
        token = identity._new_session(account)
        session = self.client.session
        session["student_token"] = token
        session.save()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "content_reads": True}, MVP_PUBLIC_URL="https://faheem.invalid"):
            self.assertEqual(401, self.client.get("/api/v1/library/navigation").status_code)
            navigation = self.client.get("/api/v1/library/navigation", {"course_id": course, "study_year": 1, "archive": "0"}, **auth).json()
            self.assertEqual([{"id": 1}], navigation["study_years"])
            self.assertEqual([recent], [year["id"] for year in navigation["academic_years"]])
            root = self.client.get("/library", {"study_year": 1, "category": ""})
            self.assertContains(root, f"/library?study_year=1&amp;category=&amp;course_id={course}")
            self.assertNotContains(root, "مقرر محجوب")
            selected = self.client.get("/library", {"study_year": 1, "course_id": course, "archive": "true", "category": "lecture"})
            self.assertContains(selected, "2024-2025")
            self.assertNotContains(selected, "2025-2026")
            self.assertContains(selected, "محاضرة مؤرشفة")
            self.assertIn("السنة 1", command(1101, "/library browse archive=1"))
            self.assertIn(f"course={course}", command(1101, "/library browse archive=1 study_year=1"))
            self.assertIn(f"academic_year={older}", command(1101, f"/library browse archive=1 study_year=1 course={course}"))
            link = command(1101, f"/library archive=1 course={course} academic_year={older} category=lecture")
            self.assertIn(f"https://faheem.invalid/library/{archive}?preview=1", link)
            self.assertIn("نسخة مؤرشفة", link)
            drive = Mock()
            drive.verified_copy.return_value = True
            drive.bytes.return_value = payload
            with patch("apps.mvp.content.GoogleDrive", return_value=drive):
                preview = self.client.get(f"/library/{archive}?preview=1")
                self.assertEqual(payload, preview.content)
                self.assertTrue(preview.headers["Content-Disposition"].startswith("inline"))

    def test_managed_download_retries_and_rechecks_without_disclosing_unverified_bytes(self):
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "Student",
                         "phone_evidence_ref": "synthetic", "password_hash": "unusable"}, returning="id")
        course = insert("courses", {"code": "OUTAGE-COURSE", "name": "Course", "original_study_year_id": 1},
                        returning="id")
        year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        payload = b"%PDF-synthetic"
        material = insert("educational_materials", {"id": uuid4(), "provider_id": "private-provider-id",
            "source_class": "contribution", "rights_ref": "synthetic", "attribution": "synthetic",
            "digest": digest(payload), "byte_size": len(payload), "course_id": course, "academic_year_id": year,
            "category": "lecture", "title": "Outage fixture lecture", "search_title": "outage fixture lecture"},
            returning="id")
        token = identity._new_session(account)
        api = f"/api/v1/library/{material}"
        web = f"/library/{material}?preview=1"
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        config = {**settings.MVP_CONFIG, "content_reads": True, "content_publication": False}
        drive = Mock()
        drive.verified_copy.return_value = True
        drive.bytes.return_value = payload
        with self.settings(MVP_CONFIG=config), patch("apps.mvp.content.GoogleDrive", return_value=drive):
            self.assertEqual(401, self.client.get(api).status_code)
            drive.verified_copy.assert_not_called()
            session = self.client.session
            session["student_token"] = token
            session.save()
            storage.reconcile_copies(drive)

            with patch("apps.mvp.content.now", return_value=now()):
                drive.verified_copy.return_value = False
                failure = self.client.get(web)
                self.assertContains(failure, "أعد فتح الرابط بعد دقيقة", status_code=503)
                self.assertContains(failure, 'href="/library"', status_code=503)
                self.assertNotContains(failure, "private-provider-id", status_code=503)
                self.assertEqual("60", failure.headers["Retry-After"])
                self.assertEqual("no-store", failure.headers["Cache-Control"])
                drive.bytes.assert_not_called()
                self.assertContains(self.client.get("/library", {"course_id": course}), "Outage fixture lecture")

                drive.verified_copy.return_value = True
                for body in (b"%PDF-otherbody", b"%PDF-short"):
                    drive.bytes.return_value = body
                    response = self.client.get(api, **auth)
                    self.assertEqual(503, response.status_code)
                    self.assertEqual("60", response.headers["Retry-After"])
                    self.assertEqual("no-store", response.headers["Cache-Control"])
                    self.assertEqual({"detail": "MANAGED_COPY_UNAVAILABLE"}, response.json())
                drive.verified_copy.side_effect = httpx.ConnectError("private-provider-id")
                self.assertEqual(503, self.client.get(api, **auth).status_code)
            self.assertEqual(1, len(query("SELECT id FROM faheem_mvp.outbox_events WHERE type=%s",
                                         ("ManagedMaterialCopyCheckRequested",))))

            drive.verified_copy.side_effect = None
            drive.bytes.return_value = b"%PDF-otherbody"
            drive.bytes.reset_mock()
            operations.dispatch_events()
            storage.reconcile_copies(drive)
            drive.bytes.assert_called_once_with("private-provider-id", managed=True)
            check = one("SELECT state,download_check_requested_at FROM faheem_mvp.managed_copy_checks")
            self.assertEqual({"state": "unavailable", "download_check_requested_at": None}, check)
            alert = one("SELECT payload FROM faheem_mvp.outbox_events WHERE type='AdministrativeNotificationRequired'")
            self.assertEqual({"code": "MANAGED_COPY_UNAVAILABLE", "operation_id": str(material)}, alert["payload"])

            def replace_provider(*args, **kwargs):
                execute("UPDATE faheem_mvp.educational_materials SET provider_id='replacement' WHERE id=%s", (material,))
                return payload

            drive.bytes.side_effect = replace_provider
            self.assertEqual(503, self.client.get(web).status_code)
            drive.bytes.side_effect = None
            drive.bytes.return_value = payload
            storage.reconcile_copies(drive)
            self.assertEqual("verified", one("SELECT state FROM faheem_mvp.managed_copy_checks")["state"])
            self.assertEqual(payload, self.client.get(web).content)
            self.assertEqual(payload, self.client.get(api, **auth).content)

            def withdraw(*args, **kwargs):
                execute("UPDATE faheem_mvp.educational_materials SET withdrawn_at=now() WHERE id=%s", (material,))
                return payload

            drive.bytes.side_effect = withdraw
            self.assertEqual(404, self.client.get(web).status_code)
            drive.reset_mock()
            self.assertEqual(404, self.client.get(api, **auth).status_code)
            drive.verified_copy.assert_not_called()

    def test_generation_accepts_only_grounded_actions_from_approved_model(self):
        checksum = digest("test")
        quote = "شرح الخوارزميات بنص المصدر."
        records = [{"id": "fixture", "digest": checksum, "excerpt": quote}]
        response = {"model_version": "expected", "items": [{"source_id": "fixture", "digest": checksum, "quote": quote}],
                    "steps": [{"action": "explain", "evidence": 0}]}
        self.assertIsNotNone(content._verified_guide(response, records, "expected"))
        self.assertIsNone(content._verified_guide(response, records, "retired"))
        response["steps"][0]["evidence"] = 1
        self.assertIsNone(content._verified_guide(response, records, "expected"))

    def test_guide_cites_only_verified_material_and_withdrawal_removes_it(self):
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "synthetic", "password_hash": "unusable"}, returning="id")
        course = insert("courses", {"code": "SYNTH-GUIDE", "name": "الخوارزميات", "original_study_year_id": 1}, returning="id")
        title, excerpt = "خوارزميات البحث", "تعمل خوارزميات البحث على إيجاد قيمة في مجموعة بيانات."
        checksum = digest("synthetic-educational-material")
        material = insert("educational_materials", {"id": uuid4(), "course_id": course, "provider_id": "test-managed-copy",
                          "source_class": "contribution", "category": "summary", "title": title, "search_title": arabic_key(title),
                          "rights_ref": "synthetic-rights", "attribution": "synthetic", "digest": checksum, "byte_size": 10}, returning="id")
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "content_reads": True, "content_publication": True,
                                       "guide_generation": True, "guide_token": "synthetic"}):
            self.assertEqual([material], [item["id"] for item in content.catalogue(search="خوارزميات")["data"]])
            content.approve_excerpt(material, 1001, "synthetic-excerpt", excerpt)
            request = content.request_guide(account, course, "خوارزميات البحث")
            self.assertEqual("queued", content.guide_detail(account, request)["state"])
            reply = Mock(is_success=True)
            reply.json.return_value = {"model_version": "fixture-v1", "items": [
                {"source_id": material, "digest": checksum, "quote": "خوارزميات البحث"}]}
            with patch("apps.mvp.content.request_json", return_value=reply):
                content.process_guide(request)
            self.assertEqual([{"source_id": material, "revision": checksum, "quote": "خوارزميات البحث"}],
                             content.guide_detail(account, request)["guide"])
            with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "guide_model_approval": "test-evaluation",
                                           "guide_model_version": "fixture-v1"}):
                generated = content.request_guide(account, course, "خوارزميات البحث")
                reply.json.return_value["steps"] = [{"action": "check", "evidence": 0}]
                with patch("apps.mvp.content.request_json", return_value=reply) as remote:
                    content.process_guide(generated)
                    content.process_guide(generated)
                remote.assert_called_once()
                plan = content.guide_detail(account, generated)["plan"]
                self.assertEqual("generated", plan["type"])
                self.assertEqual(material, plan["steps"][0]["citation"]["source_id"])
            self.assertEqual("source_only", content.guide_detail(account, generated)["state"])
            with self.assertRaises(Rejected):
                content.guide_detail(account + 1, request)
            content.withdraw(material, 1001, "synthetic-review")
            self.assertEqual({"id": request, "state": "source_only", "guide": None, "sources": []},
                             content.guide_detail(account, request))
            self.assertEqual([], content.catalogue()["data"])
