import json
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, call, patch
from uuid import uuid4

import httpx
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.utils.timezone import now

from .. import ingestion, operations, storage
from ..drive import DriveError, GoogleDrive, check_placement, reconsider_missing, verify_drive_configuration
from ..publication import source_priority
from ..support import digest, execute, insert, json_value, one, query
from ..telegram import command
from .test_publication import PublicationFixture


_ROOT = "test-root"
_DRIVE = "test-shared-drive"
_FOLDER = "application/vnd.google-apps.folder"


def metadata(provider_id, parent, *, mime="application/pdf", version=1):
    return {"id": provider_id, "name": provider_id, "driveId": _DRIVE, "trashed": False,
            "parents": [parent] if parent else [], "mimeType": mime, "version": str(version),
            "size": "10", "createdTime": "2025-09-01T00:00:00Z",
            "modifiedTime": f"2025-10-{version:02}T00:00:00Z"}


class ManagedCopyPermissionTest(SimpleTestCase):
    def test_drive_credentials_use_distinct_scopes_and_block_faculty_mutations(self):
        config = {**settings.MVP_CONFIG, "faculty_drive_credentials": "faculty.json", "managed_drive_credentials": "managed.json"}
        faculty = Mock(service_account_email="faculty@example.invalid", valid=True, token="synthetic-faculty")
        managed = Mock(service_account_email="managed@example.invalid", valid=True, token="synthetic-managed")
        with self.settings(MVP_CONFIG=config), patch("apps.mvp.drive.service_account.Credentials.from_service_account_file") as credential, \
                patch("apps.mvp.drive.httpx.request") as request:
            credential.side_effect = (faculty, managed, faculty)
            drive = GoogleDrive()
            drive._request("GET", "https://provider.invalid/faculty")
            drive._request("GET", "https://provider.invalid/platform", True)
            self.assertEqual([call("faculty.json", scopes=["https://www.googleapis.com/auth/drive.readonly"]),
                              call("managed.json", scopes=["https://www.googleapis.com/auth/drive"]), call("faculty.json")],
                             credential.call_args_list)
            self.assertEqual(["Bearer synthetic-faculty", "Bearer synthetic-managed"],
                             [item.kwargs["headers"]["Authorization"] for item in request.call_args_list])
            with self.assertRaisesRegex(DriveError, "FACULTY_DRIVE_READ_ONLY"):
                drive._request("DELETE", "https://provider.invalid/faculty")
            self.assertEqual(2, request.call_count)

            credential.side_effect = (faculty, faculty)
            with self.assertRaisesRegex(DriveError, "DRIVE_IDENTITIES_MUST_DIFFER"):
                GoogleDrive()._request("GET", "https://provider.invalid/platform", True)
            self.assertEqual(2, request.call_count)

    def test_download_budget_covers_credentials_metadata_and_media(self):
        credential = Mock(valid=False)

        def refresh(transport):
            transport(url="https://provider.invalid/token", method="POST")
            credential.valid = True

        credential.refresh.side_effect = refresh
        with patch("apps.mvp.drive.monotonic", side_effect=[100, 101, 109, 121]), \
                patch("apps.mvp.drive.Request") as auth_transport, \
                patch("apps.mvp.drive.httpx.request") as request, \
                patch("apps.mvp.drive.httpx.stream") as stream:
            drive = GoogleDrive(budget_seconds=20)
            drive.credentials["managed"] = credential
            request.return_value.json.return_value = metadata("copy", "managed-root")
            drive.metadata("copy", managed=True)
            self.assertEqual((5, 5), auth_transport.return_value.call_args.kwargs["timeout"])
            self.assertEqual(11, request.call_args.kwargs["timeout"].read)
            with self.assertRaisesRegex(DriveError, "DRIVE_REQUEST_DEADLINE_EXCEEDED"):
                drive.bytes("copy", managed=True)
            stream.assert_not_called()

    def test_malformed_metadata_is_a_drive_error(self):
        drive = GoogleDrive()
        for body in (b"[]", b"null", b"malformed json"):
            with self.subTest(body=body), patch.object(drive, "_request", return_value=httpx.Response(200, content=body)):
                with self.assertRaisesRegex(DriveError, "DRIVE_METADATA_UNAVAILABLE"):
                    drive.metadata("copy", managed=True)

    def test_verification_checks_later_permission_pages_and_published_view(self):
        principal = {"type": "user", "emailAddress": "managed@example.invalid"}
        checksum = "a" * 64
        drive = GoogleDrive()
        first = {"permissions": [principal], "nextPageToken": "continuation"}
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "managed_drive_acl": [principal["emailAddress"]],
                                       "managed_drive_folder": "managed-root"}), \
                patch.object(drive, "metadata", return_value={**metadata("copy", "managed-root"), "sha256Checksum": checksum}), \
                patch.object(drive, "_request") as request:
            def reply(data):
                return Mock(is_success=True, **{"json.return_value": data})

            request.side_effect = [reply(first), reply({"permissions": [principal]})]
            self.assertTrue(drive.verified_copy("copy", checksum, 10))
            self.assertEqual("published", request.call_args_list[0].kwargs["params"]["includePermissionsForView"])
            self.assertEqual("continuation", request.call_args_list[1].kwargs["params"]["pageToken"])
            request.side_effect = [reply(first), reply({"permissions": [{"type": "anyone", "view": "published"}]})]
            self.assertFalse(drive.verified_copy("copy", checksum, 10))
            request.side_effect = [reply({"permissions": []})]
            self.assertFalse(drive.verified_copy("copy", checksum, 10))

    def test_metadata_tracks_confirmed_deletion_distinct_from_forbidden_403(self):
        drive = GoogleDrive()
        for gone in (404, 410):
            with patch.object(drive, "_request", return_value=httpx.Response(gone)):
                self.assertIsNone(drive.metadata("gone-file"))
                self.assertTrue(drive.is_deleted("gone-file"))
        with patch.object(drive, "_request", return_value=httpx.Response(403)):
            self.assertIsNone(drive.metadata("gone-file"))
            self.assertFalse(drive.is_deleted("gone-file"))
        with patch.object(drive, "_request", return_value=httpx.Response(404)):
            self.assertIsNone(drive.metadata("gone-file"))
            self.assertTrue(drive.is_deleted("gone-file"))
        with patch.object(drive, "_request", return_value=httpx.Response(200, json=metadata("gone-file", "root"))):
            self.assertIsNotNone(drive.metadata("gone-file"))
            self.assertFalse(drive.is_deleted("gone-file"))


@skipUnless(connection.vendor == "postgresql", "Drive boundary checks require PostgreSQL")
class DriveDestinationTest(PublicationFixture, TestCase):
    def setUp(self):
        self.seed()
        self.flags = {**settings.MVP_CONFIG, "faculty_drive_credentials": "faculty.json", "managed_drive_credentials": "managed.json",
                      "managed_drive_folder": "platform-root", "managed_marks_year_folders": {"2025": "platform-year"},
                      "managed_drive_acl": ["platform@example.invalid"]}
        self.enterContext(self.settings(MVP_CONFIG=self.flags))
        execute("UPDATE faheem_mvp.faculty_roots SET provider_drive_id=%s WHERE id=%s", (_DRIVE, _ROOT))
        self.pdf = b"%PDF-synthetic"
        self.objects = {
            _ROOT: {**metadata(_ROOT, None, mime=_FOLDER),
                    "capabilities": {"canListChildren": True, "canEdit": False, "canAddChildren": False}},
            "platform-root": {**metadata("platform-root", None, mime=_FOLDER), "driveId": "platform-drive",
                              "capabilities": {"canAddChildren": True}},
            "platform-year": {**metadata("platform-year", "platform-root", mime=_FOLDER), "name": "2025-2026",
                              "driveId": "platform-drive", "capabilities": {"canAddChildren": True}},
            "copy-result": {**metadata("copy-result", "platform-year"), "driveId": "platform-drive",
                            "size": len(self.pdf), "sha256Checksum": digest(self.pdf)},
        }
        self.permissions = {key: [{"type": "user", "emailAddress": "platform@example.invalid"}]
                            for key in ("platform-root", "platform-year", "copy-result")}
        self.drive = GoogleDrive()
        self.requests = self.enterContext(patch.object(self.drive, "_request", side_effect=self._request))

    def _request(self, method, url, managed=False, **kwargs):
        path = url.split("/drive/v3/files", 1)[1].strip("/").split("/")
        if method == "POST":
            self.assertTrue(managed)
            self.assertIn(b'"parents": ["platform-year"]', kwargs["content"])
            return httpx.Response(200, json={"id": "copy-result"})
        if method in {"PATCH", "DELETE"}:
            self.assertTrue(managed)
            self.assertEqual(["copy-result"], path)
            if method == "PATCH":
                self.assertEqual({"trashed": True}, kwargs["json"])
                return httpx.Response(200, json={"trashed": True})
            return httpx.Response(204)
        self.assertEqual("GET", method)
        if len(path) == 2 and path[-1] == "permissions":
            self.assertTrue(managed)
            return httpx.Response(200, json={"permissions": self.permissions[path[0]]})
        if path == [""]:
            if not managed:
                self.assertEqual(1, kwargs["params"]["pageSize"])
            return httpx.Response(200, json={"files": []})
        self.assertEqual(path[0] != _ROOT, managed)
        return httpx.Response(200, json=self.objects[path[0]])

    def test_stage_verifies_both_destination_acls_before_sending_pdf(self):
        for folder in ("platform-root", "platform-year"):
            with self.subTest(folder=folder):
                previous = self.permissions[folder]
                self.permissions[folder] = [{"type": "anyone"}]
                self.requests.reset_mock()
                with self.assertRaisesRegex(DriveError, "MANAGED_DESTINATION_ACL_UNVERIFIED"):
                    self.drive.stage_copy("operation", self.pdf, year=2025)
                self.assertTrue(all(entry.args[0] == "GET" for entry in self.requests.call_args_list))
                self.permissions[folder] = previous

        self.requests.reset_mock()
        self.assertEqual("copy-result", self.drive.stage_copy("operation", self.pdf, year=2025))
        actions = [(item.args[0], item.args[1].rsplit("/files", 1)[1]) for item in self.requests.call_args_list]
        self.assertLess(actions.index(("GET", "/platform-root/permissions")), actions.index(("POST", "")))
        self.assertLess(actions.index(("GET", "/platform-year/permissions")), actions.index(("POST", "")))
        self.assertGreater(actions.index(("GET", "/copy-result/permissions")), actions.index(("POST", "")))

    def test_stage_and_delete_reject_shared_drive_overlap(self):
        for key in ("platform-root", "platform-year", "copy-result"):
            self.objects[key]["driveId"] = _DRIVE
        for action in (lambda: self.drive.stage_copy("operation", self.pdf, year=2025),
                       lambda: self.drive.delete_managed("copy-result")):
            with self.assertRaisesRegex(DriveError, "DRIVE_STORAGE_OVERLAP"):
                action()
        self.assertTrue(all(entry.args[0] == "GET" for entry in self.requests.call_args_list))

    def test_acl_drift_does_not_prevent_cleanup_inside_verified_managed_storage(self):
        self.permissions["platform-year"] = [{"type": "anyone"}]
        self.assertTrue(self.drive.delete_managed("copy-result"))
        self.assertEqual(["PATCH", "DELETE"], [item.args[0] for item in self.requests.call_args_list if item.args[0] != "GET"])

    def test_delete_managed_accepts_concurrent_404_only_after_ownership_check(self):
        base = self._request

        def already_gone(method, url, managed=False, **kwargs):
            if method == "DELETE":
                return httpx.Response(404)
            return base(method, url, managed=managed, **kwargs)

        self.requests.side_effect = already_gone
        self.assertTrue(self.drive.delete_managed("copy-result"))
        self.assertEqual(["PATCH", "DELETE"], [item.args[0] for item in self.requests.call_args_list if item.args[0] != "GET"])

    def test_preflight_checks_approved_roots_and_reports_only_redacted_counts(self):
        output = StringIO()
        with patch("apps.mvp.drive.GoogleDrive", return_value=self.drive):
            call_command("mvp", "drive-preflight", stdout=output)
            self.assertEqual({"status": "verified", "faculty_roots_checked": 1, "managed_year_folders_checked": 1},
                             json.loads(output.getvalue()))
            self.assertTrue(all(entry.args[0] == "GET" for entry in self.requests.call_args_list))
            self.objects[_ROOT]["capabilities"]["canEdit"] = True
            with self.assertRaisesMessage(CommandError, "FACULTY_PROVIDER_ACCESS_NOT_READ_ONLY"):
                call_command("mvp", "drive-preflight", stdout=StringIO())
            self.objects[_ROOT]["capabilities"]["canEdit"] = False
            self.objects["platform-year"]["capabilities"]["canAddChildren"] = False
            with self.assertRaisesMessage(CommandError, "MANAGED_DESTINATION_NOT_WRITABLE"):
                call_command("mvp", "drive-preflight", stdout=StringIO())


@skipUnless(connection.vendor == "postgresql", "Drive sync requires PostgreSQL")
class DriveSyncTest(PublicationFixture, TestCase):
    def setUp(self):
        self.seed()
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(MVP_PRIVATE_ROOT=Path(directory),
                                       MVP_CONFIG={**settings.MVP_CONFIG, "official_ingestion": True}))
        execute("UPDATE faheem_mvp.faculty_roots SET provider_drive_id=%s WHERE id=%s", (_DRIVE, _ROOT))
        self.root_metadata = metadata(_ROOT, None, mime=_FOLDER)
        self.drive = Mock()
        self.drive.metadata.return_value = self.root_metadata
        self.drive.bytes.return_value = b"%PDF-test!"
        self.drive.children.return_value = {"files": []}
        self.enterContext(patch("apps.mvp.operations.GoogleDrive", return_value=self.drive))

    @staticmethod
    def allow_retry():
        execute("UPDATE faheem_mvp.drive_scan_runs SET next_attempt_at=now()-interval '1 minute'")

    def test_faculty_inventory_never_enters_a_managed_destination(self):
        managed = metadata("configured-platform", _ROOT, mime=_FOLDER)
        self.drive.children.return_value = {"files": [managed]}
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "managed_drive_folder": managed["id"]}):
            operations.scan()
            self.assertFalse(check_placement(self.drive, _ROOT, metadata("blocked-pdf", managed["id"])))
        self.drive.children.assert_called_once_with(_ROOT, _DRIVE, None)
        self.drive.bytes.assert_not_called()
        self.assertEqual("MANAGED_STORAGE_EXCLUDED", one("""
            SELECT reason FROM faheem_mvp.drive_file_dispositions WHERE root_id=%s AND provider_id=%s
        """, (_ROOT, managed["id"]))["reason"])

    def test_scan_prepares_marks_before_teaching_and_advances_one_aged_root(self):
        teaching = ("first-teaching", "second-teaching")
        for root in teaching:
            insert("faculty_roots", {"id": root, "academic_year_id": self.year, "provider_drive_id": _DRIVE,
                                    "evidence_ref": "synthetic", "approved_at": now()})
        self.drive.metadata.side_effect = lambda root: metadata(root, None, mime=_FOLDER)
        order = []
        promote = False

        def children(root, drive_id, page_token):
            order.append(root)
            if root == _ROOT:
                return {"files": [metadata("official-pdf", _ROOT)]}
            self.assertIsNotNone(one("SELECT 1 FROM faheem_mvp.processing_jobs WHERE scope_id=%s", (self.scope,)))
            if promote and root == teaching[1] and page_token is None:
                return {"files": [], "nextPageToken": "ordinary-page-two"}
            return {"files": []}

        self.drive.children.side_effect = children
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "content_publication": True}):
            operations.scan()
            self.assertEqual([_ROOT, *teaching], order)
            execute("""
                UPDATE faheem_mvp.drive_scan_runs
                SET completed_at=now()-CASE WHEN root_id=%s THEN interval '25 minutes' ELSE interval '20 minutes' END
                WHERE root_id=ANY(%s)
            """, (teaching[1], list(teaching)))
            order.clear()
            promote = True
            operations.scan()
            self.assertEqual([teaching[1], _ROOT, teaching[0]], order)
            self.assertEqual("ordinary-page-two", one("""
                SELECT page_token FROM faheem_mvp.drive_scan_runs WHERE root_id=%s AND state='running'
            """, (teaching[1],))["page_token"])
            order.clear()
            operations.scan(requested_only=True)
            self.assertEqual([teaching[1]], order)
            self.assertIsNone(one("SELECT 1 FROM faheem_mvp.drive_scan_runs WHERE root_id=%s AND state='running'", (teaching[1],)))

    def test_failed_page_is_replayed_without_losing_earlier_observations(self):
        first = metadata("first", _ROOT)
        second = metadata("second", _ROOT, version=2)
        outsider = metadata("wrong-root", "unapproved")
        text = metadata("non-pdf", _ROOT, mime="text/plain")
        first_page = {"files": [first, outsider, text], "nextPageToken": "page-two"}
        second_page = {"files": [second]}
        self.drive.children.side_effect = [first_page, second_page, second_page]
        self.drive.bytes.side_effect = [b"%PDF-test!", DriveError("DRIVE_DOWNLOAD_RETRY"), b"%PDF-test!"]
        operations.scan()
        run = one("SELECT page_token,state,error_code FROM faheem_mvp.drive_scan_runs")
        self.assertEqual({"page_token": "page-two", "state": "running", "error_code": "DRIVE_DOWNLOAD_RETRY"}, run)
        self.assertEqual(0, one("SELECT count(*) AS count FROM faheem_mvp.processing_jobs")["count"])
        self.assertEqual("unavailable", one("SELECT availability FROM faheem_mvp.drive_files WHERE provider_id='second'")["availability"])
        self.allow_retry()
        operations.scan(requested_only=True)
        preferred = one("""
            SELECT f.provider_id FROM faheem_mvp.processing_jobs j JOIN faheem_mvp.source_metadata_observations o
            ON o.id=j.observation_id JOIN faheem_mvp.drive_files f ON f.id=o.file_id
        """)
        self.assertEqual("second", preferred["provider_id"])
        self.assertEqual(2, one("SELECT count(*) AS count FROM faheem_mvp.source_metadata_observations")["count"])
        self.assertIsNone(one("SELECT 1 FROM faheem_mvp.drive_files WHERE provider_id='wrong-root'"))
        self.assertEqual([{"provider_id": "non-pdf", "reason": "UNSUPPORTED_MIME_TYPE"}],
                         query("SELECT provider_id,reason FROM faheem_mvp.drive_file_dispositions"))
        self.assertEqual([call(_ROOT, _DRIVE, None), call(_ROOT, _DRIVE, "page-two"), call(_ROOT, _DRIVE, "page-two")],
                         self.drive.children.call_args_list)

    def test_invalid_page_token_restarts_folder_and_reuses_durable_observations(self):
        item = metadata("preexisting", _ROOT)
        first = {"files": [item], "nextPageToken": "expired"}
        self.drive.children.side_effect = [first, DriveError("DRIVE_PAGE_TOKEN_INVALID"), {"files": [item]}]
        operations.scan()
        run = one("SELECT state,pending_folders,page_token FROM faheem_mvp.drive_scan_runs")
        self.assertEqual({"state": "running", "pending_folders": [_ROOT], "page_token": None}, run)
        operations.scan(requested_only=True)
        self.assertEqual("completed", one("SELECT state FROM faheem_mvp.drive_scan_runs")["state"])
        self.drive.bytes.assert_called_once_with("preexisting")

    def test_folder_move_during_listing_and_reconciliation_retry(self):
        _, moved_id = self.observe("moved-pdf", 1)
        self.observe("inside-pdf", 2)
        folder = metadata("moving", _ROOT, mime=_FOLDER)
        inside = metadata("inside-pdf", _ROOT, version=2)
        metadata_by_id = {
            _ROOT: self.root_metadata, "moving": metadata("moving", "outside", mime=_FOLDER),
            "outside": metadata("outside", None, mime=_FOLDER), "moved-pdf": metadata("moved-pdf", "moving"),
        }

        def read_metadata(provider_id):
            if provider_id == "inside-pdf" and provider_id not in metadata_by_id:
                raise DriveError("DRIVE_METADATA_UNAVAILABLE")
            return metadata_by_id.get(provider_id)

        self.drive.children.return_value = {"files": [folder]}
        self.drive.metadata.side_effect = read_metadata
        operations.scan()
        run = one("SELECT state,reconcile_after_id FROM faheem_mvp.drive_scan_runs")
        self.assertEqual({"state": "running", "reconcile_after_id": moved_id}, run)
        self.assertEqual("withdrawn", one("SELECT availability FROM faheem_mvp.drive_files WHERE id=%s", (moved_id,))["availability"])
        self.drive.reset_mock()
        metadata_by_id["inside-pdf"] = inside
        self.allow_retry()
        operations.scan(requested_only=True)
        self.assertEqual("completed", one("SELECT state FROM faheem_mvp.drive_scan_runs")["state"])
        self.drive.children.assert_not_called()
        self.assertEqual([call(_ROOT), call("inside-pdf")], self.drive.metadata.call_args_list)

    def test_rename_with_matching_sha256_skips_redownload_while_content_change_creates_new_snapshot(self):
        pdf_1 = b"%PDF-1.7-first"
        pdf_2 = b"%PDF-1.7-updated"
        base = {**metadata("marks-a", _ROOT, version=1), "size": str(len(pdf_1)), "sha256Checksum": digest(pdf_1)}
        renamed = {**base, "name": "renamed-marks.pdf", "version": "2", "modifiedTime": "2025-10-02T00:00:00Z"}
        edited = {**renamed, "version": "3", "size": str(len(pdf_2)), "sha256Checksum": digest(pdf_2),
                  "modifiedTime": "2025-10-03T00:00:00Z"}
        self.drive.children.side_effect = [{"files": [base]}, {"files": [renamed]}, {"files": [edited]}]
        self.drive.bytes.side_effect = [pdf_1, pdf_2]

        operations.scan()
        first_obs = one("SELECT revision_id,discovery_order FROM faheem_mvp.source_metadata_observations WHERE provider_version=1")
        self.assertEqual(1, self.drive.bytes.call_count)

        operations.scan()
        second_obs = one("SELECT revision_id,discovery_order FROM faheem_mvp.source_metadata_observations WHERE provider_version=2")
        self.assertEqual(first_obs, second_obs)
        self.assertEqual(1, self.drive.bytes.call_count)
        self.assertEqual("renamed-marks.pdf", one("SELECT name FROM faheem_mvp.drive_files WHERE provider_id='marks-a'")["name"])

        operations.scan()
        third_obs = one("SELECT revision_id,discovery_order FROM faheem_mvp.source_metadata_observations WHERE provider_version=3")
        self.assertNotEqual(first_obs["revision_id"], third_obs["revision_id"])
        self.assertGreater(third_obs["discovery_order"], first_obs["discovery_order"])
        self.assertEqual(2, self.drive.bytes.call_count)

    def test_source_priority_tie_breakers_unavailable_hold_and_deleted_before_and_after_commit(self):
        root_row = one("SELECT * FROM faheem_mvp.faculty_roots WHERE id=%s", (_ROOT,))
        a = {**metadata("src-a", _ROOT, version=1), "createdTime": "2025-09-01T00:00:00Z", "modifiedTime": "2025-10-05T00:00:00Z"}
        b = {**metadata("src-b", _ROOT, version=1), "createdTime": "2025-09-02T00:00:00Z", "modifiedTime": "2025-10-05T00:00:00Z"}
        c = {**metadata("src-c", _ROOT, version=1), "createdTime": "2025-09-02T00:00:00Z", "modifiedTime": "2025-10-05T00:00:00Z"}
        self.drive.children.side_effect = [{"files": [a, b]}, {"files": [a, b, c]}]
        operations.scan()
        self.assertEqual("src-b", source_priority(self.scope)["provider_id"])

        operations.scan()
        self.assertEqual("src-c", source_priority(self.scope)["provider_id"])

        file_c = one("SELECT * FROM faheem_mvp.drive_files WHERE provider_id='src-c'")
        obs_c = one("SELECT * FROM faheem_mvp.source_metadata_observations WHERE file_id=%s", (file_c["id"],))
        self.drive.metadata.return_value = None
        self.drive.is_deleted.return_value = False
        self.assertFalse(ingestion._eligible(self.drive, file_c, obs_c))
        self.assertEqual("unavailable", one("SELECT availability FROM faheem_mvp.drive_files WHERE id=%s", (file_c["id"],))["availability"])
        self.assertEqual(("src-c", "unavailable"), (source_priority(self.scope)["provider_id"], source_priority(self.scope)["availability"]))
        self.assertIsNone(ingestion.prepare_marks(self.scope))

        # Confirmed 404/trashed deletion disqualifies src-c before commit and allows src-b to publish.
        self.drive.is_deleted.return_value = True
        self.assertFalse(ingestion._eligible(self.drive, file_c, obs_c))
        self.assertEqual("deleted", one("SELECT availability FROM faheem_mvp.drive_files WHERE id=%s", (file_c["id"],))["availability"])
        self.assertEqual("src-b", source_priority(self.scope)["provider_id"])

        job = self.prepare()
        insert("managed_copies", {"revision_id": job["revision_id"], "provider_id": "copy-src-b", "verified_at": now()})
        self.assertEqual("published", self.finish(job, [self.row(1, 88)]))
        file_a = one("SELECT * FROM faheem_mvp.drive_files WHERE provider_id='src-a'")
        obs_a = one("SELECT * FROM faheem_mvp.source_metadata_observations WHERE file_id=%s", (file_a["id"],))
        self.drive.metadata.return_value = {**a, "trashed": True}
        self.assertFalse(ingestion._eligible(self.drive, file_a, obs_a))
        self.assertEqual("deleted", one("SELECT availability FROM faheem_mvp.drive_files WHERE id=%s", (file_a["id"],))["availability"])

        file_b = one("SELECT * FROM faheem_mvp.drive_files WHERE provider_id='src-b'")
        self.drive.metadata.return_value = {**b, "trashed": True}
        reconsider_missing(self.drive, root_row, file_b)
        self.assertEqual("deleted", one("SELECT availability FROM faheem_mvp.drive_files WHERE id=%s", (file_b["id"],))["availability"])
        self.assertEqual(88, self.grades()[0]["final_mark"])

    def test_recursive_tree_throttling_isolation_rescan_and_sync_lag_telemetry(self):
        course = one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["course_id"]
        recent = (now() - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        insert("telegram_admins", {"telegram_id": 42, "role": "super_admin", "scopes": json_value([])})
        insert("faculty_roots", {"id": "teaching-root", "academic_year_id": self.year, "provider_drive_id": _DRIVE,
                                "evidence_ref": "synthetic", "approved_at": now()})
        insert("teaching_roots", {"root_id": "teaching-root", "course_id": course, "category": "lecture",
                                  "rights_ref": "synthetic-rights"})
        execute("UPDATE faheem_mvp.faculty_roots SET approved_at=now()-interval '1 hour' WHERE id IN (%s,'teaching-root')", (_ROOT,))

        sub_a = metadata("sub-a", _ROOT, mime=_FOLDER)
        sub_b = metadata("sub-b", "sub-a", mime=_FOLDER)
        bad_txt = metadata("bad-txt", _ROOT, mime="text/plain")
        nested_pdf = {**metadata("nested-marks", "sub-b"), "modifiedTime": recent}
        teaching_pdf = {**metadata("teach-lec", "teaching-root"), "modifiedTime": recent}
        meta = {_ROOT: self.root_metadata, "sub-a": sub_a, "sub-b": sub_b, "teaching-root": metadata("teaching-root", None, mime=_FOLDER)}
        self.drive.metadata.side_effect = lambda provider_id: meta.get(provider_id)
        throttled = True

        def children(folder, drive_id, page_token):
            if folder == _ROOT:
                return {"files": [sub_a, bad_txt]}
            if folder == "sub-a":
                return {"files": [sub_b]}
            if folder == "sub-b":
                if throttled:
                    raise DriveError("DRIVE_LIST_RETRY")
                return {"files": [nested_pdf]}
            if folder == "teaching-root":
                return {"files": [teaching_pdf]}
            return {"files": []}

        self.drive.children.side_effect = children
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "official_ingestion": True, "content_publication": True}):
            operations.scan()
            run = one("SELECT id,state,pending_folders,failure_count,error_code FROM faheem_mvp.drive_scan_runs WHERE root_id=%s", (_ROOT,))
            self.assertEqual("running", run["state"])
            self.assertEqual(["sub-b"], run["pending_folders"])
            self.assertEqual((1, "DRIVE_LIST_RETRY"), (run["failure_count"], run["error_code"]))
            self.assertEqual("completed", one("SELECT state FROM faheem_mvp.drive_scan_runs WHERE root_id='teaching-root'")["state"])

            for expected_count in range(2, 6):
                self.allow_retry()
                operations.scan(requested_only=True)
                self.assertEqual(expected_count, one("SELECT failure_count FROM faheem_mvp.drive_scan_runs WHERE id=%s", (run["id"],))["failure_count"])
            self.assertEqual(1, self.events("AdministrativeNotificationRequired"))
            self.assertEqual("DRIVE_SCAN_DELAYED", one("SELECT payload FROM faheem_mvp.outbox_events WHERE type='AdministrativeNotificationRequired'")["payload"]["code"])
            status = operations.status()
            self.assertEqual((1, 1), (status["drive_scan_failures"], status["quarantined_drive_files"]))
            sources_listing = command(42, "/sources")
            self.assertIn("quarantine_count", sources_listing)
            self.assertNotIn("bad-txt", sources_listing)

            throttled = False
            self.allow_retry()
            rescan_id = operations.request_rescan(42, _ROOT, "ops-retry")
            operations.scan(requested_only=True)
            self.assertIsNotNone(one("SELECT completed_at FROM faheem_mvp.drive_rescan_requests WHERE id=%s", (rescan_id,))["completed_at"])
            self.assertEqual("completed", one("SELECT state FROM faheem_mvp.drive_scan_runs WHERE id=%s", (run["id"],))["state"])
            self.assertEqual(0, operations.status()["drive_scan_failures"])

            job = self.prepare()
            insert("managed_copies", {"revision_id": job["revision_id"], "provider_id": "copy-nested", "folder_id": "platform-year", "verified_at": now()})
            self.assertEqual("published", self.finish(job, [self.row(1, 91)]))
            teach_rev = one("""
                SELECT r.id,r.digest,r.byte_size FROM faheem_mvp.source_revisions r
                JOIN faheem_mvp.drive_files f ON f.id=r.file_id WHERE f.provider_id='teach-lec'
            """)
            insert("educational_materials", {
                "id": uuid4(), "course_id": course, "academic_year_id": self.year, "source_revision_id": teach_rev["id"],
                "provider_id": "copy-teach", "source_class": "faculty", "category": "lecture", "rights_ref": "synthetic-rights",
                "title": "Lecture", "search_title": "lecture", "attribution": "faculty",
                "digest": teach_rev["digest"], "byte_size": teach_rev["byte_size"],
            })

            lag = operations.operational_metrics()["drive_sync_lag_last_day"]
            self.assertEqual(2, lag["change_to_discovery"]["samples"])
            self.assertEqual(2, lag["change_to_visibility"]["samples"])
            self.assertGreaterEqual(lag["change_to_discovery"]["max_seconds"], 240)
            self.assertGreaterEqual(lag["change_to_visibility"]["max_seconds"], 240)
            encoded_lag = json.dumps(lag)
            self.assertNotIn("nested-marks", encoded_lag)
            self.assertNotIn("teach-lec", encoded_lag)

    def test_managed_copy_year_folder_staging_repair_alerts_and_retryable_cleanup(self):
        course = one("SELECT course_id FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["course_id"]
        flags = {**settings.MVP_CONFIG, "official_ingestion": True, "content_publication": True,
                 "managed_deletion": True, "managed_drive_folder": "platform-root",
                 "managed_marks_year_folders": {"2025": "platform-year"},
                 "alert_window_minutes": 0, "checkpoint_key": "synthetic-checkpoint-key-for-s03-test"}
        pdf_1 = b"%PDF-1.7-marks-v1"
        pdf_2 = b"%PDF-1.7-marks-v2"
        rev_1, _ = self.observe("marks-v1", 1)
        ref_1 = one("SELECT snapshot_ref FROM faheem_mvp.source_revisions WHERE id=%s", (rev_1,))["snapshot_ref"]
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s WHERE id=%s", (digest(pdf_1), len(pdf_1), rev_1))
        execute("DELETE FROM faheem_mvp.managed_copies WHERE revision_id=%s", (rev_1,))

        with TemporaryDirectory() as tmp, self.settings(MVP_PRIVATE_ROOT=Path(tmp), MVP_CONFIG=flags):
            snapshots = Path(tmp, "snapshots")
            snapshots.mkdir()
            snapshot_1 = snapshots / f"{ref_1}.pdf"
            snapshot_1.write_bytes(pdf_1)

            job_1 = self.prepare()
            execute("UPDATE faheem_mvp.processing_jobs SET state='running' WHERE id=%s", (job_1["id"],))
            self.drive.stage_copy.return_value = "staged-bad"
            self.assertTrue(storage.ensure_marks_copy(job_1, one("SELECT * FROM faheem_mvp.source_revisions WHERE id=%s", (rev_1,)), pdf_1, self.drive))
            staged = one("SELECT id,provider_id,folder_id,revoked_at FROM faheem_mvp.managed_copies WHERE revision_id=%s", (rev_1,))
            self.assertEqual(("staged-bad", "platform-year", None), (staged["provider_id"], staged["folder_id"], staged["revoked_at"]))

            # Before commit: public or digest-corrupted copy fails verification and gets replaced cleanly.
            self.drive.verified_copy.return_value = False
            self.drive.stage_copy.return_value = "copy-v1"
            self.assertTrue(storage.ensure_marks_copy(job_1, one("SELECT * FROM faheem_mvp.source_revisions WHERE id=%s", (rev_1,)), pdf_1, self.drive))
            self.assertEqual("copy-v1", one("SELECT provider_id FROM faheem_mvp.managed_copies WHERE id=%s", (staged["id"],))["provider_id"])
            self.assertIsNotNone(one("SELECT 1 FROM faheem_mvp.retired_managed_files WHERE provider_id='staged-bad'"))

            # Commit promotes staged copy to current marks publication v1.
            self.assertEqual("published", self.finish(job_1, [self.row(1, 70)]))
            self.assertEqual(1, one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["version"])

            # Post-commit outage with temporarily missing snapshot triggers deduplicated redacted alert.
            snapshot_1.unlink()
            self.drive.metadata.return_value = None
            storage.reconcile_copies(self.drive)
            execute("UPDATE faheem_mvp.managed_copy_checks SET checked_at=now()-interval '20 minutes'")
            storage.reconcile_copies(self.drive)
            check = one("SELECT state FROM faheem_mvp.managed_copy_checks WHERE reference=%s", (str(staged["id"]),))
            self.assertEqual("unavailable", check["state"])
            self.assertEqual(1, operations.status()["unavailable_managed_copies"])
            alerts = query("SELECT payload FROM faheem_mvp.outbox_events WHERE type='AdministrativeNotificationRequired'")
            self.assertEqual([{"code": "MANAGED_COPY_UNAVAILABLE", "operation_id": staged["id"]}], [row["payload"] for row in alerts])

            # Restoring bytes repairs the copy inside the year folder without creating a new publication version.
            snapshot_1.write_bytes(pdf_1)
            self.drive.stage_copy.return_value = "copy-v1-repaired"
            execute("UPDATE faheem_mvp.managed_copy_checks SET checked_at=now()-interval '20 minutes'")
            storage.reconcile_copies(self.drive)
            repaired = one("SELECT provider_id,folder_id FROM faheem_mvp.managed_copies WHERE id=%s", (staged["id"],))
            self.assertEqual(("copy-v1-repaired", "platform-year"), (repaired["provider_id"], repaired["folder_id"]))
            self.assertEqual("repaired", one("SELECT state FROM faheem_mvp.managed_copy_checks WHERE reference=%s", (str(staged["id"]),))["state"])
            self.assertEqual(0, operations.status()["unavailable_managed_copies"])
            self.assertEqual(1, one("SELECT version FROM faheem_mvp.publication_scopes WHERE id=%s", (self.scope,))["version"])
            self.assertEqual(1, self.events("MarksPublicationCommitted"))
            self.assertIsNotNone(one("SELECT 1 FROM faheem_mvp.retired_managed_files WHERE provider_id='copy-v1'"))

            # Mark v1 unavailable again, then publish v2 -> revokes v1 and clears active unavailable counter.
            snapshot_1.unlink()
            execute("UPDATE faheem_mvp.managed_copy_checks SET checked_at=now()-interval '20 minutes'")
            storage.reconcile_copies(self.drive)
            self.assertEqual(1, operations.status()["unavailable_managed_copies"])

            rev_2, _ = self.observe("marks-v2", 2)
            ref_2 = one("SELECT snapshot_ref FROM faheem_mvp.source_revisions WHERE id=%s", (rev_2,))["snapshot_ref"]
            execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s WHERE id=%s", (digest(pdf_2), len(pdf_2), rev_2))
            execute("DELETE FROM faheem_mvp.managed_copies WHERE revision_id=%s", (rev_2,))
            (snapshots / f"{ref_2}.pdf").write_bytes(pdf_2)
            job_2 = self.prepare()
            execute("UPDATE faheem_mvp.processing_jobs SET state='running' WHERE id=%s", (job_2["id"],))
            self.drive.verified_copy.return_value = True
            self.drive.stage_copy.return_value = "copy-v2"
            self.assertTrue(storage.ensure_marks_copy(job_2, one("SELECT * FROM faheem_mvp.source_revisions WHERE id=%s", (rev_2,)), pdf_2, self.drive))
            self.assertEqual("published", self.finish(job_2, [self.row(1, 82)]))
            self.assertIsNotNone(one("SELECT revoked_at FROM faheem_mvp.managed_copies WHERE id=%s", (staged["id"],))["revoked_at"])
            self.assertIsNone(one("SELECT revoked_at FROM faheem_mvp.managed_copies WHERE revision_id=%s", (rev_2,))["revoked_at"])
            self.assertEqual(0, operations.status()["unavailable_managed_copies"])

            # Permitted teaching archive is preserved while withdrawn/revoked/retired files use retryable cleanup.
            archived_mat = insert("educational_materials", {
                "id": uuid4(), "course_id": course, "academic_year_id": self.year, "provider_id": "archived-mat",
                "source_class": "faculty", "category": "lecture", "rights_ref": "synthetic-rights", "title": "Archived",
                "search_title": "archived", "attribution": "faculty", "digest": digest("arch"), "byte_size": 4,
                "archived_at": now(),
            }, returning="id")
            withdrawn_mat = insert("educational_materials", {
                "id": uuid4(), "course_id": course, "academic_year_id": self.year, "provider_id": "withdrawn-mat",
                "source_class": "faculty", "category": "lecture", "rights_ref": "synthetic-rights", "title": "Withdrawn",
                "search_title": "withdrawn", "attribution": "faculty", "digest": digest("with"), "byte_size": 4,
                "withdrawn_at": now(),
            }, returning="id")
            cleanup = Mock()
            fail_once = {"staged-bad"}

            def delete_item(provider_id):
                if provider_id in fail_once:
                    fail_once.remove(provider_id)
                    raise DriveError("TRANSIENT_DELETE_ERROR")
                return True

            cleanup.delete_managed.side_effect = delete_item
            operations.run_retention(cleanup)
            self.assertNotIn("archived-mat", [item.args[0] for item in cleanup.delete_managed.call_args_list])
            self.assertIsNone(one("SELECT 1 FROM faheem_mvp.managed_copy_checks WHERE reference=%s", (str(staged["id"]),)))
            self.assertIsNotNone(one("SELECT deletion_verified_at FROM faheem_mvp.managed_copies WHERE id=%s", (staged["id"],))["deletion_verified_at"])
            self.assertIsNotNone(one("SELECT deletion_verified_at FROM faheem_mvp.educational_materials WHERE id=%s", (withdrawn_mat,))["deletion_verified_at"])
            self.assertIsNone(one("SELECT deletion_verified_at FROM faheem_mvp.retired_managed_files WHERE provider_id='staged-bad'")["deletion_verified_at"])
            self.assertIsNotNone(one("SELECT deletion_verified_at FROM faheem_mvp.retired_managed_files WHERE provider_id='copy-v1'")["deletion_verified_at"])
            self.assertIsNone(one("SELECT deletion_verified_at FROM faheem_mvp.educational_materials WHERE id=%s", (archived_mat,))["deletion_verified_at"])

            operations.run_retention(cleanup)
            self.assertIsNotNone(one("SELECT deletion_verified_at FROM faheem_mvp.retired_managed_files WHERE provider_id='staged-bad'")["deletion_verified_at"])
