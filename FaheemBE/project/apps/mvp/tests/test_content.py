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

    def test_s09_faculty_rename_archive_audit_and_revocation_clears_linked_guides(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from .. import drive as drive_mod

        year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        course = insert("courses", {"code": "S09-LEC", "name": "بنية الحاسوب", "original_study_year_id": 2}, returning="id")
        root = {"id": "s09-teaching-root", "academic_year_id": year, "scope_id": None,
                "evidence_ref": "s09-root-ev", "approved_at": "2025-01-01"}
        insert("faculty_roots", root)
        insert("teaching_roots", {"root_id": root["id"], "course_id": course, "category": "lecture", "rights_ref": "s09-rights"})
        file_id = insert("drive_files", {"root_id": root["id"], "provider_id": "s09-mat-file", "parent_id": root["id"],
                                         "name": "المحاضرة 1.pdf", "availability": "available"}, returning="id")
        account = insert("student_accounts", {"phone": "0912345609", "display_name": "S09 Student",
                         "phone_evidence_ref": "s09-phone", "password_hash": "unusable"}, returning="id")

        drive = Mock()
        config = {**settings.MVP_CONFIG, "content_publication": True, "content_reads": True, "ingestion_token": "mock"}
        with TemporaryDirectory() as tmp, self.settings(MVP_PRIVATE_ROOT=Path(tmp), MVP_CONFIG=config):
            snapshots = Path(tmp, "snapshots")
            snapshots.mkdir()
            data1 = b"%PDF-1.7 s09 lecture v1"
            d1 = digest(data1)
            (snapshots / "s09-snap-1.pdf").write_bytes(data1)
            rev1 = insert("source_revisions", {"file_id": file_id, "digest": d1, "byte_size": len(data1),
                          "snapshot_ref": "s09-snap-1"}, returning="id")
            insert("source_metadata_observations", {"file_id": file_id, "revision_id": rev1, "provider_version": 1,
                   "modified_at": "2025-10-01", "created_at": "2025-10-01", "discovery_order": 1})
            drive.metadata.return_value = {"version": "1", "parents": [root["id"]], "trashed": False}
            drive.stage_copy.return_value = "s09-copy-1"
            validated = Mock(status_code=200)
            validated.json.return_value = {"safe": True, "pdf_digest": d1}
            content.queue_teaching(drive, root, "s09-mat-file", 1)
            with patch("apps.mvp.content.request_json", return_value=validated):
                content.process_teaching(drive)

            mat1 = one("SELECT id,title FROM faheem_mvp.educational_materials WHERE source_revision_id=%s", (rev1,))
            self.assertEqual("المحاضرة 1.pdf", mat1["title"])
            self.assertEqual(1, one("SELECT count(*) AS c FROM faheem_mvp.security_audit WHERE action='faculty_material_published' AND subject_ref=%s", (str(mat1["id"]),))["c"])

            # Rename in Drive (same digest/revision, version 2) updates existing material title without duplication.
            execute("UPDATE faheem_mvp.drive_files SET name='المحاضرة المعدلة 1.pdf' WHERE id=%s", (file_id,))
            insert("source_metadata_observations", {"file_id": file_id, "revision_id": rev1, "provider_version": 2,
                   "modified_at": "2025-10-02", "created_at": "2025-10-01", "discovery_order": 1})
            drive.metadata.return_value = {"version": "2", "parents": [root["id"]], "trashed": False}
            self.assertEqual("published", content.publish_teaching(drive, root, "s09-mat-file", 2))
            self.assertEqual("المحاضرة المعدلة 1.pdf", one("SELECT title FROM faheem_mvp.educational_materials WHERE id=%s", (mat1["id"],))["title"])
            self.assertEqual(1, one("SELECT count(*) AS c FROM faheem_mvp.security_audit WHERE action='faculty_material_renamed' AND subject_ref=%s", (str(mat1["id"]),))["c"])

            # Second revision archives the first with audit and updates linked guides.
            guide_v1 = insert("guide_requests", {"id": uuid4(), "account_id": account, "course_id": course,
                              "topic": "v1 topic", "state": "ready", "source_ids": json_value([str(mat1["id"])]),
                              "result": json_value([])}, returning="id")
            data2 = b"%PDF-1.7 s09 lecture v2"
            d2 = digest(data2)
            (snapshots / "s09-snap-2.pdf").write_bytes(data2)
            rev2 = insert("source_revisions", {"file_id": file_id, "digest": d2, "byte_size": len(data2),
                          "snapshot_ref": "s09-snap-2"}, returning="id")
            insert("source_metadata_observations", {"file_id": file_id, "revision_id": rev2, "provider_version": 3,
                   "modified_at": "2025-10-03", "created_at": "2025-10-01", "discovery_order": 2})
            drive.metadata.return_value = {"version": "3", "parents": [root["id"]], "trashed": False}
            drive.stage_copy.return_value = "s09-copy-2"
            validated.json.return_value = {"safe": True, "pdf_digest": d2}
            content.queue_teaching(drive, root, "s09-mat-file", 3)
            with patch("apps.mvp.content.request_json", return_value=validated):
                content.process_teaching(drive)
            mat2 = one("SELECT id FROM faheem_mvp.educational_materials WHERE source_revision_id=%s", (rev2,))
            self.assertEqual("source_only", one("SELECT state FROM faheem_mvp.guide_requests WHERE id=%s", (guide_v1,))["state"])
            self.assertEqual(1, one("SELECT count(*) AS c FROM faheem_mvp.security_audit WHERE action='faculty_material_archived' AND subject_ref=%s", (str(mat1["id"]),))["c"])

            # Withdrawing the source file immediately hides material and invalidates linked guides.
            guide_v2 = insert("guide_requests", {"id": uuid4(), "account_id": account, "course_id": course,
                              "topic": "v2 topic", "state": "ready", "source_ids": json_value([str(mat2["id"])]),
                              "result": json_value([])}, returning="id")
            drive_mod.change_availability({"id": file_id, "scope_id": None}, "withdrawn")
            self.assertEqual([], content.catalogue(course=course, archive=True)["data"])
            self.assertEqual("unavailable", one("SELECT state FROM faheem_mvp.guide_requests WHERE id=%s", (guide_v2,))["state"])

    def test_s09_300_item_library_boundary_branch_counts_and_telegram_search_parity(self):
        account = insert("student_accounts", {"phone": "0912345610", "display_name": "S09 Boundary",
                         "phone_evidence_ref": "s09-phone-2", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 1109})
        token = identity._new_session(account)
        session = self.client.session
        session["student_token"] = token
        session.save()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

        course = insert("courses", {"code": "S09-BIG", "name": "النظم الموزعة", "original_study_year_id": 3}, returning="id")
        year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        payload = b"%PDF-1.7 s09-boundary"
        checksum = digest(payload)
        for idx in range(1, 301):
            title = "محاضرة نادرة خاصة" if idx == 300 else f"محاضرة موزعة {idx:03d}"
            insert("educational_materials", {
                "id": uuid4(), "provider_id": f"s09-mat-{idx}", "course_id": course, "academic_year_id": year,
                "source_class": "faculty", "category": "lecture", "rights_ref": "s09-rights",
                "attribution": "كلية الهندسة المعلوماتية", "digest": checksum, "byte_size": len(payload),
                "title": title, "search_title": arabic_key(title),
            })

        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "content_reads": True}, MVP_PUBLIC_URL="https://faheem.invalid"):
            nav = self.client.get("/api/v1/library/navigation", {"study_year": 3, "course_id": course}, **auth).json()
            self.assertEqual(300, nav["branch_counts"]["study_years"]["3"])
            self.assertEqual(300, nav["branch_counts"]["courses"][str(course)])
            self.assertEqual(300, nav["branch_counts"]["academic_years"][str(year)])

            p1 = self.client.get("/api/v1/library", {"page": 1}, **auth).json()
            p12 = self.client.get("/api/v1/library", {"page": 12}, **auth).json()
            self.assertEqual(300, p1["total"])
            self.assertEqual(12, p1["last_page"])
            self.assertEqual(25, len(p1["data"]))
            self.assertEqual(25, len(p12["data"]))

            web_html = self.client.get("/library", {"study_year": 3, "course_id": course}).content.decode()
            self.assertIn("السنة 3 (300)", web_html)
            self.assertIn("مصدر رسمي من الكلية", web_html)

            tg_browse = command(1109, "/library browse")
            self.assertIn("السنة 3 (300)", tg_browse)
            tg_search = command(1109, "/library | نادرة")
            self.assertIn("محاضرة نادرة خاصة", tg_search)
            self.assertIn("السنة 3", tg_search)
            self.assertIn("مصدر رسمي من الكلية", tg_search)

    def test_s10_contribution_consented_attribution_quota_quarantine_expiry_and_verified_takedown(self):
        from ..telegram import handle_one, accept_update

        account = insert("student_accounts", {"phone": "0912345611", "display_name": "خالد السالم",
                         "phone_evidence_ref": "s10-phone", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 1110})
        mod = 1142
        insert("telegram_admins", {"telegram_id": mod, "role": "admin", "scopes": json_value(["content"])})
        course = insert("courses", {"code": "S10-CON", "name": "هندسة البرمجيات 2", "original_study_year_id": 3}, returning="id")
        year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        insert("course_offerings", {"course_id": course, "academic_year_id": year})

        body = b"%PDF-1.7 s10 contribution body"
        checksum = digest(body)
        preview = Mock()
        preview.pdf.return_value = body
        preview.document.return_value = "sent"
        scanner = Mock(is_success=True)
        scanner.json.return_value = {"clean": True, "digest": checksum}

        token = identity._new_session(account)
        session = self.client.session
        session["student_token"] = token
        session.save()

        config = {
            **settings.MVP_CONFIG, "contribution_policy": "s10-rights", "content_reads": True,
            "content_publication": True, "managed_deletion": True,
            "scanner_url": "https://scanner.invalid", "scanner_token": "fixture",
        }
        with self.settings(MVP_CONFIG=config, MVP_PUBLIC_URL="https://faheem.invalid"):
            reply1 = command(1110, f"/contribute {course} rights-1 year=2025 type=summary public=1 ملخص شامل", document="tg-doc-1")
            c1 = reply1.split()[-1]
            reply2 = command(1110, f"/contribute {course} rights-2 year=2025 type=reference public=0 مرجع صامت", document="tg-doc-2")
            c2 = reply2.split()[-1]

            with patch("apps.mvp.content.httpx.post", return_value=scanner):
                drive = Mock()
                drive.stage_copy.side_effect = ["s10-copy-1", "s10-copy-2"]
                drive.verified_copy.return_value = True
                drive.bytes.return_value = body
                drive.delete_managed.return_value = True

                for idx, cid in enumerate((c1, c2), start=201):
                    accept_update({"update_id": idx, "message": {"from": {"id": mod, "is_bot": False},
                                   "chat": {"id": mod, "type": "private"}, "text": f"/review_content {cid}"}})
                    self.assertTrue(handle_one(preview))
                    command(mod, f"/approve_content {cid} mod-proof-{idx}")
                    self.assertTrue(content.publish_contribution(cid, preview, drive))

            cat = content.catalogue(course=course)
            by_title = {item["title"]: item for item in cat["data"]}
            self.assertEqual("مساهمة: خالد السالم", by_title["ملخص شامل"]["attribution"])
            self.assertEqual("مساهمة طلابية", by_title["مرجع صامت"]["attribution"])
            self.assertIsNotNone(by_title["ملخص شامل"]["submitted_at"])

            web_lib = self.client.get("/library", {"course_id": course}).content.decode()
            self.assertIn("مساهمة: خالد السالم", web_lib)
            self.assertNotIn("0912345611", web_lib)
            tg_lib = command(1110, f"/library course={course}")
            self.assertIn("مساهمة: خالد السالم", tg_lib)
            self.assertNotIn("0912345611", tg_lib)

            # Report -> withdrawal withdraws material, linked zanqa resource, and deletes managed copy on retention.
            mat1 = by_title["ملخص شامل"]["id"]
            zanqa_id = content.curate(mod, course, "zanqa", mat1, "ملخص للزنقة", "curate-proof", zanqa_section="notes", revision_day=1)
            report_id = content.report_material(account, mat1, "rights")
            command(mod, f"/review_material_report {report_id} withdraw takedown-proof")
            self.assertEqual("withdrawn", one("SELECT state FROM faheem_mvp.course_resources WHERE id=%s", (zanqa_id,))["state"])
            with patch("apps.mvp.operations.GoogleDrive", return_value=drive):
                operations.run_retention(drive)
            self.assertIsNotNone(one("SELECT deletion_verified_at FROM faheem_mvp.educational_materials WHERE id=%s", (mat1,))["deletion_verified_at"])

            # Quarantine expiry after 7 days and daily upload quota (20 items).
            stale_id = content.submit_contribution(account, course, "مساهمة مهملة", "rights-q", "tg-doc-stale", year=2025)
            execute("UPDATE faheem_mvp.contributions SET created_at=now()-interval '8 days' WHERE id=%s", (stale_id,))
            operations.run_retention(drive)
            self.assertEqual("rejected", one("SELECT state FROM faheem_mvp.contributions WHERE id=%s", (stale_id,))["state"])
            self.assertEqual(1, one("SELECT count(*) AS c FROM faheem_mvp.security_audit WHERE action='contribution_quarantine_expired' AND subject_ref=%s", (str(stale_id),))["c"])

            for q in range(18):
                content.submit_contribution(account, course, f"حصة {q}", "rights-quota", f"tg-q-{q}", year=2025)
            with self.assertRaises(Rejected) as quota_err:
                content.submit_contribution(account, course, "تجاوز الحد", "rights-quota", "tg-q-over", year=2025)
            self.assertEqual(429, quota_err.exception.status)

    def test_s10_year_independent_and_provenance_tips_across_channels(self):
        account = insert("student_accounts", {"phone": "0912345612", "display_name": "S10 Tips",
                         "phone_evidence_ref": "s10-tips-phone", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 1111})
        mod = 1143
        insert("telegram_admins", {"telegram_id": mod, "role": "admin", "scopes": json_value(["content"])})
        course = insert("courses", {"code": "S10-TIP", "name": "الذكاء الصنعي", "original_study_year_id": 4}, returning="id")
        y24 = insert("academic_years", {"start_year": 2024, "label": "2024-2025"}, returning="id")
        y25 = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        insert("course_offerings", {"course_id": course, "academic_year_id": y24})
        insert("course_offerings", {"course_id": course, "academic_year_id": y25})
        token = identity._new_session(account)
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()

        config = {**settings.MVP_CONFIG, "contribution_policy": "s10-rights", "content_reads": True}
        with self.settings(MVP_CONFIG=config):
            # Attachments on /tip_draft are rejected.
            with self.assertRaises(Rejected):
                command(1111, f"/tip_draft {course} tip-rights عنوان غير مسموح | نص نصيحة مرفق", document="bad-doc")

            # Year-independent tip via Web, API, and Telegram + legacy year-scoped provenance tip.
            self.assertEqual(302, self.client.post("/study-tips", {
                "course": course, "rights": "web-rights", "title": "نصيحة عامة عبر الويب",
                "body": "ابدأ بحل المسائل العملية في كل فصل دون تأجيل.",
            }).status_code)
            api_resp = self.client.post("/api/v1/student/study-tips/draft", {
                "course": course, "rights": "api-rights", "title": "نصيحة عامة عبر الواجهة",
                "body": "ركّز على فهم الخوارزميات الأساسية وأمثلة المحاضرات.",
            }, content_type="application/json", **auth)
            self.assertEqual(201, api_resp.status_code)
            tg_reply = command(1111, f"/tip_draft {course} tg-rights نصيحة بلا سنة | راجع ملخصات المختبر قبل الامتحان.")
            tg_tip = tg_reply.split()[-1]

            legacy_tip = content.create_tip(account, course, 2024, "old-rights", "نصيحة سنة سابقة", "حافظ على حل أسئلة دورة 2024.")
            content.submit_tip(account, legacy_tip)
            command(mod, f"/moderate_tip {legacy_tip} approve mod-old")

            for tip in content.owned_tips(account):
                if tip["state"] == "draft":
                    content.submit_tip(account, tip["id"])
                    command(mod, f"/moderate_tip {tip['id']} approve mod-tip")

            tips = content.published_tips(course)
            self.assertEqual(4, len(tips))
            provenance_by_title = {row["title"]: row["academic_year"] for row in tips}
            self.assertIsNone(provenance_by_title["نصيحة بلا سنة"])
            self.assertEqual("2024-2025", provenance_by_title["نصيحة سنة سابقة"])
            zanqa_html = self.client.get(f"/zanqa/{course}").content.decode()
            self.assertIn("نصيحة بلا سنة", zanqa_html)
            self.assertIn("2024-2025", zanqa_html)
            for row in content.owned_tips(account):
                if row["title"] in {"نصيحة عامة عبر الويب", "نصيحة عامة عبر الواجهة"}:
                    command(mod, f"/moderate_tip {row['id']} withdraw mod-trim")
            tg_tips = command(1111, f"/tips {course}")
            self.assertIn("نصيحة بلا سنة", tg_tips)
            self.assertIn("2024-2025", tg_tips)

    def test_s10_student_software_steps_moderation_and_categorized_zanqa_roadmap(self):
        account = insert("student_accounts", {"phone": "0912345613", "display_name": "سارة مهند",
                         "phone_evidence_ref": "s10-sw-phone", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 1112})
        mod = 1144
        insert("telegram_admins", {"telegram_id": mod, "role": "admin", "scopes": json_value(["content"])})
        course = insert("courses", {"code": "S10-SW", "name": "الشبكات الحاسوبية", "original_study_year_id": 3}, returning="id")
        year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        insert("course_offerings", {"course_id": course, "academic_year_id": year})

        token = identity._new_session(account)
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()

        config = {
            **settings.MVP_CONFIG, "contribution_policy": "s10-rights", "content_reads": True,
            "content_publication": True, "guide_generation": False,
            "software_hosts": ["downloads.example.invalid"],
        }
        with self.settings(MVP_CONFIG=config, MVP_PUBLIC_URL="https://faheem.invalid"):
            # Unapproved software host is rejected.
            bad = self.client.post("/api/v1/library/software/draft", {
                "course_id": course, "title": "أداة غير موثوقة", "url": "https://evil.example/app.zip",
                "setup_steps": ["حمّل الملف", "ثبّت الحزمة"],
            }, content_type="application/json", **auth)
            self.assertEqual(422, bad.status_code)

            # Student submits ordered software guide via Web and API, plus moderation queue.
            self.assertEqual(302, self.client.post("/library/software", {
                "course_id": course, "title": "دليل Wireshark", "url": "https://downloads.example.invalid/wireshark",
                "platform": "Windows", "version": "4.2", "requirements": "64-bit",
                "setup_steps": "تنزيل المثبت الرسمي\nتفعيل Npcap\nتشغيل الفحص الأول", "description": "تثبيت محلل الحزم",
            }).status_code)
            api_sw = self.client.post("/api/v1/library/software/draft", {
                "course_id": course, "title": "دليل Packet Tracer", "url": "https://downloads.example.invalid/pt",
                "setup_steps": ["تسجيل الدخول", "تثبيت الحزمة"],
            }, content_type="application/json", **auth)
            self.assertEqual(201, api_sw.status_code)
            sw_id = api_sw.json()["id"]

            queue_text = command(mod, "/moderation")
            self.assertIn("software", queue_text)
            command(mod, f"/moderate_resource {sw_id} approve sw-approved")
            for row in query("SELECT id FROM faheem_mvp.course_resources WHERE state='submitted'"):
                command(mod, f"/moderate_resource {row['id']} approve sw-web-approved")

            sw_web = self.client.get("/library/software", {"course_id": course}).content.decode()
            self.assertIn("تنزيل المثبت الرسمي", sw_web)
            self.assertIn("setup-steps", sw_web)
            sw_tg = command(1112, f"/software {course}")
            self.assertIn("خطوات الإعداد: 1. تسجيل الدخول", sw_tg)

            # Categorized 2-3 day Zanqa workspace remains usable during guide_generation=False.
            mat = insert("educational_materials", {
                "id": uuid4(), "course_id": course, "academic_year_id": year, "provider_id": "s10-zanqa-copy",
                "source_class": "faculty", "category": "summary", "title": "بنك أسئلة الشبكات",
                "search_title": "بنك اسيله الشبكات", "rights_ref": "fac-rights", "attribution": "كلية الهندسة المعلوماتية",
                "digest": digest("zanqa-bytes"), "byte_size": 128,
            }, returning="id")
            command(mod, f"/curate {course} zanqa {mat} curate-z section=past_questions day=2 بنك الدورات | أسئلة متكررة لليوم الثاني")
            zanqa_html = self.client.get(f"/zanqa/{course}").content.decode()
            self.assertIn("أسئلة دورات متكررة · اليوم 2", zanqa_html)
            self.assertIn("بنك الدورات", zanqa_html)
            zanqa_tg = command(1112, f"/zanqa {course}")
            self.assertIn("أسئلة دورات متكررة", zanqa_tg)
            self.assertIn("اليوم 2", zanqa_tg)

    def test_s11_guide_provenance_missing_topics_uncertainty_refresh_and_budget_isolation(self):
        from datetime import timedelta

        account = insert("student_accounts", {"phone": "0912345614", "display_name": "S11 Guide",
                         "phone_evidence_ref": "s11-phone", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 1113})
        mod = 1145
        insert("telegram_admins", {"telegram_id": mod, "role": "admin", "scopes": json_value(["content"])})
        course = insert("courses", {"code": "S11-AI", "name": "الأمن الشبكي", "original_study_year_id": 4}, returning="id")
        year = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        sess = insert("exam_sessions", {"academic_year_id": year, "label": "الأولى", "official_order": 1}, returning="id")
        insert("course_offerings", {"course_id": course, "academic_year_id": year})
        insert("assessment_slots", {"course_id": course, "academic_year_id": year, "exam_session_id": sess})
        scope = insert("publication_scopes", {"course_id": course, "academic_year_id": year, "exam_session_id": sess, "state": "none"}, returning="id")

        body = b"%PDF-1.7 s11 material"
        checksum = digest(body)
        mat = insert("educational_materials", {
            "id": uuid4(), "course_id": course, "academic_year_id": year, "provider_id": "s11-copy",
            "source_class": "faculty", "category": "lecture", "title": "محاضرة التشفير",
            "search_title": "محاضره التشفير", "rights_ref": "s11-rights", "attribution": "كلية الهندسة المعلوماتية",
            "digest": checksum, "byte_size": len(body),
        }, returning="id")

        token = identity._new_session(account)
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        session = self.client.session
        session["student_token"] = token
        session.save()

        config = {
            **settings.MVP_CONFIG, "content_reads": True, "guide_generation": True,
            "guide_token": "s11-token", "guide_model_approval": "s11-eval", "guide_model_version": "s11-ar-v1",
            "guide_daily_budget": 1,
        }
        with self.settings(MVP_CONFIG=config, MVP_PUBLIC_URL="https://faheem.invalid"):
            content.approve_excerpt(mat, mod, "s11-ex", "بروتوكول المصافحة يعتمد على التبادل الآمن. يبدأ التشفير بتوليد المفتاح.")
            content.manage_guide_source(mod, mat, scope, "s11-scope", section="بروتوكول الكمومي المتقدم")

            gid = content.request_guide(account, course, "التشفير الكمومي", scope=scope, minutes=45)
            reply = Mock(is_success=True)
            reply.json.return_value = {
                "model_version": "s11-ar-v1",
                "items": [{"source_id": mat, "digest": checksum, "quote": "يبدأ التشفير بتوليد المفتاح."}],
                "steps": [{"action": "explain", "evidence": 0}],
            }
            with patch("apps.mvp.content.request_json", return_value=reply) as remote:
                content.process_guide(gid)
                sent_payload = remote.call_args.args[3]
                self.assertNotIn("account_id", sent_payload)
                self.assertNotIn("0912345614", str(sent_payload))

            detail = content.guide_detail(account, gid)
            self.assertEqual("ready", detail["state"])
            self.assertEqual("s11-ar-v1", detail["model_version"])
            self.assertIsNotNone(detail["generated_at"])
            self.assertIn("الكمومي", detail["missing_topics"])
            self.assertIn("لا تتوفر لها تغطية كافية", detail["uncertainty"])

            web_html = self.client.get(f"/guide/{gid}").content.decode()
            self.assertIn("s11-ar-v1", web_html)
            self.assertIn("وقت التوليد", web_html)
            self.assertIn("محاور تفتقر إلى تغطية مصدرية كافية", web_html)
            self.assertIn("مقتطف نصي من المصدر", web_html)
            self.assertIn(f"/library/{mat}/report", web_html)

            tg_detail = command(1113, f"/guide_status {gid}")
            self.assertIn("وقت التوليد", tg_detail)
            self.assertIn("s11-ar-v1", tg_detail)
            self.assertIn("الكمومي", tg_detail)
            self.assertIn(f"/report_content {mat} incorrect", tg_detail)

            # Global generation budget exhaustion falls back cleanly to source_only.
            gid2 = content.request_guide(account, course, "التشفير")
            self.assertEqual("source_only", one("SELECT state FROM faheem_mvp.guide_requests WHERE id=%s", (gid2,))["state"])

            # Revoking the syllabus source invalidates the guide, and refresh re-queues under current eligibility.
            command(mod, f"/revoke_guide_source {mat} {scope} revoke-s11")
            stale = content.guide_detail(account, gid)
            self.assertEqual("source_only", stale["state"])
            self.assertIn("source_only", stale["state"])
            content.manage_guide_source(mod, mat, scope, "s11-reapprove", section="بروتوكول التشفير")

            with self.settings(MVP_CONFIG={**config, "guide_daily_budget": 10}):
                refresh_api = self.client.post(f"/api/v1/guides/{gid}/refresh", {}, content_type="application/json", **auth)
                self.assertEqual(202, refresh_api.status_code)
                tg_ref = command(1113, f"/guide_refresh {gid}")
                self.assertIn("/guide_status", tg_ref)

                # Late execution past _GUIDE_STAGE_LIMIT expires to source_only rather than publishing late output.
                late_id = refresh_api.json()["id"]
                execute("UPDATE faheem_mvp.guide_requests SET requested_at=%s WHERE id=%s",
                        (now() - timedelta(minutes=5), late_id))
                content.expire_guides(late_id)
                self.assertEqual("source_only", one("SELECT state FROM faheem_mvp.guide_requests WHERE id=%s", (late_id,))["state"])

                # Per-account daily limit (5) rejects 6th request with 429.
                content.request_guide(account, course, "طلب خامس")
                with self.assertRaises(Rejected) as limit_err:
                    content.request_guide(account, course, "طلب سادس")
                self.assertEqual(429, limit_err.exception.status)

    def test_u17_live_scanner_http_service_verifies_clean_and_rejects_infected(self):
        import os
        import socket
        import struct
        import sys
        import threading
        from http.server import HTTPServer
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[5]
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from services.scanner.server import Handler as ScannerHandler

        class _LoopbackClamd:
            def __init__(self):
                self.infected = False
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._sock.bind(("127.0.0.1", 0))
                self._sock.listen(4)
                self.port = self._sock.getsockname()[1]
                self._stop = False
                self._thread = threading.Thread(target=self._serve, daemon=True)
                self._thread.start()

            def _serve(self):
                self._sock.settimeout(0.2)
                while not self._stop:
                    try:
                        conn, _ = self._sock.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    with conn:
                        conn.settimeout(3)
                        if conn.recv(10) != b"zINSTREAM\0":
                            continue
                        while True:
                            size, = struct.unpack("!I", conn.recv(4))
                            if size == 0:
                                break
                            remaining = size
                            while remaining:
                                remaining -= len(conn.recv(remaining))
                        conn.sendall(b"stream: Eicar-Test-Signature FOUND\0" if self.infected else b"stream: OK\0")

            def close(self):
                self._stop = True
                self._sock.close()
                self._thread.join(timeout=2)

        clamd = _LoopbackClamd()
        self.addCleanup(clamd.close)
        httpd = HTTPServer(("127.0.0.1", 0), ScannerHandler)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        course = insert("courses", {"code": "CS170", "name": "الأمن السيبراني", "original_study_year_id": 2}, returning="id")
        insert("telegram_admins", {"telegram_id": 1701, "role": "admin", "scopes": json_value(["content"])})
        student = insert("student_accounts", {"phone": "0912345617", "display_name": "طالب فحص",
                         "phone_evidence_ref": "u17-phone", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": student, "telegram_id": 1702})

        clean_pdf = b"%PDF-1.7 u17 clean lecture"
        infected_pdf = b"%PDF-1.7 u17 infected payload"

        telegram = Mock()
        telegram.pdf.side_effect = lambda fid: clean_pdf if fid == "tg-clean-17" else infected_pdf
        telegram.document.return_value = "sent"

        scanner_url = f"http://127.0.0.1:{httpd.server_address[1]}"
        cfg = {**settings.MVP_CONFIG, "contribution_policy": "u17-policy", "scanner_url": scanner_url,
               "scanner_token": "u17-scanner-secret"}
        env = {"FAHEEM_SCANNER_TOKEN": "u17-scanner-secret", "FAHEEM_CLAMAV_HOST": "127.0.0.1",
               "FAHEEM_CLAMAV_PORT": str(clamd.port)}
        with self.settings(MVP_CONFIG=cfg), patch.dict(os.environ, env, clear=False):
            clean_id = content.submit_contribution(student, course, "ملخص آمن", "rights-17a", "tg-clean-17")
            dirty_id = content.submit_contribution(student, course, "ملخص مصاب", "rights-17b", "tg-dirty-17")
            self.assertTrue(content.preview_contribution(1701, clean_id, telegram))
            clean_row = one("SELECT scanner_state,scanner_digest,preview_digest FROM faheem_mvp.contributions WHERE id=%s", (clean_id,))
            self.assertEqual({"scanner_state": "clean", "scanner_digest": digest(clean_pdf),
                              "preview_digest": digest(clean_pdf)}, clean_row)

            clamd.infected = True
            self.assertFalse(content.preview_contribution(1701, dirty_id, telegram))
            dirty_row = one("SELECT state,scanner_state,scanner_digest FROM faheem_mvp.contributions WHERE id=%s", (dirty_id,))
            self.assertEqual({"state": "rejected", "scanner_state": "rejected",
                              "scanner_digest": digest(infected_pdf)}, dirty_row)
            self.assertEqual(1, one("SELECT count(*) AS c FROM faheem_mvp.security_audit WHERE action='contribution_scanner_rejected' AND subject_ref=%s", (str(dirty_id),))["c"])

    def test_fr_com_04_study_tips_full_lifecycle_pagination_and_canonical_course_parity(self):
        course = insert("courses", {"code": "COM04", "name": "بنية الحواسيب", "original_study_year_id": 2}, returning="id")
        y24 = insert("academic_years", {"start_year": 2024, "label": "2024-2025"}, returning="id")
        y25 = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        insert("course_offerings", {"course_id": course, "academic_year_id": y24})
        insert("course_offerings", {"course_id": course, "academic_year_id": y25})
        mod = 1148
        insert("telegram_admins", {"telegram_id": mod, "role": "admin", "scopes": json_value(["content"])})

        author1 = insert("student_accounts", {"phone": "0912345618", "display_name": "طالب نصائح أول",
                         "phone_evidence_ref": "com04-p1", "password_hash": "unusable"}, returning="id")
        author2 = insert("student_accounts", {"phone": "0912345619", "display_name": "طالب نصائح ثان",
                         "phone_evidence_ref": "com04-p2", "password_hash": "unusable"}, returning="id")
        author3 = insert("student_accounts", {"phone": "0912345620", "display_name": "طالب نصائح ثالث",
                         "phone_evidence_ref": "com04-p3", "password_hash": "unusable"}, returning="id")
        insert("telegram_bindings", {"account_id": author1, "telegram_id": 1118})

        token1 = identity._new_session(author1)
        session = self.client.session
        session["student_token"] = token1
        session.save()
        auth1 = {"HTTP_AUTHORIZATION": f"Bearer {token1}"}

        cfg = {**settings.MVP_CONFIG, "contribution_policy": "com04-policy", "content_reads": True}
        with self.settings(MVP_CONFIG=cfg):
            # 1) Reject -> Edit -> Resubmit -> Approve lifecycle via Web & Telegram, and block editing after publish.
            tg_draft = command(1118, f"/tip_draft {course} 2024 com04-tg-r نصيحة مرفوضة أولاً | محتوى أولي قابل للتعديل لاحقاً.")
            tg_id = tg_draft.split()[-1]
            command(1118, f"/tip_submit {tg_id}")
            self.assertIn("com04-tg-r", command(mod, f"/review_tip {tg_id}"))
            command(mod, f"/moderate_tip {tg_id} reject mod-need-clarity")
            self.assertEqual("rejected", one("SELECT state FROM faheem_mvp.study_tips WHERE id=%s", (tg_id,))["state"])

            # Student sees rejected tip with course name + year on Web /study-tips and Telegram /my_tips.
            web_tips_html = self.client.get("/study-tips").content.decode()
            self.assertIn("بنية الحواسيب", web_tips_html)
            self.assertIn("2024-2025", web_tips_html)
            self.assertIn("بنية الحواسيب", command(1118, "/my_tips"))

            # Student edits rejected tip via Web -> state returns to draft, then submits and gets approved for publication.
            self.assertEqual(302, self.client.post(f"/study-tips/{tg_id}", {
                "action": "edit", "title": "نصيحة منقّحة لدورة 2024",
                "body": "تم تعديل النصيحة بإضافة شرح أمثلة المعالجات بشكل أوضح.",
            }).status_code)
            self.assertEqual("draft", one("SELECT state FROM faheem_mvp.study_tips WHERE id=%s", (tg_id,))["state"])
            self.assertEqual(302, self.client.post(f"/study-tips/{tg_id}", {"action": "submit"}).status_code)
            command(mod, f"/moderate_tip {tg_id} approve mod-ok-2024")
            with self.assertRaises(Rejected):
                content.edit_tip(author1, tg_id, "تعديل غير مسموح", "محاولة تعديل بعد النشر النهائي.")

            # Audit trail recorded drafted, edited, submitted, and published events.
            actions = {row["action"] for row in query(
                "SELECT action FROM faheem_mvp.security_audit WHERE subject_ref=%s", (tg_id,)
            )}
            self.assertTrue({"study_tip_drafted", "study_tip_edited", "study_tip_submitted", "study_tip_published"} <= actions)

            # 2) Same canonical course receives 11 published tips across 2024 & 2025 -> Telegram /tips paginates cleanly!
            created_ids = []
            for idx, (acct, yr) in enumerate(
                [(author1, 2025), (author1, 2025), (author1, 2024)]
                + [(author2, 2025)] * 4
                + [(author3, 2024)] * 3,
                start=2,
            ):
                tip_id = content.create_tip(acct, course, yr, f"com04-r-{idx}", f"نصيحة مراجعة رقم {idx:02d}",
                                            f"ملخص مراجعة منظم ومفيد جداً للطالب رقم {idx:02d}.")
                content.submit_tip(acct, tip_id)
                command(mod, f"/moderate_tip {tip_id} approve mod-batch-{idx}")
                created_ids.append(tip_id)

            api_tips = self.client.get(f"/api/v1/courses/{course}/study-tips", **auth1).json()
            self.assertEqual(11, len(api_tips))
            api_owned = self.client.get("/api/v1/student/study-tips", **auth1).json()
            self.assertEqual("بنية الحواسيب", api_owned[0]["course_name"])

            page1 = command(1118, f"/tips {course}")
            self.assertIn(f"التالي · /tips {course} p2", page1)
            page2 = command(1118, f"/tips {course} p2")
            self.assertIn(f"السابق · /tips {course} p1", page2)
            self.assertIn("نصيحة منقّحة لدورة 2024", page1 + "\n" + page2)
