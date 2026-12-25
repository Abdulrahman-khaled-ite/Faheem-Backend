"""Unit tests for Faheem Google Drive operator CLI and idempotent hierarchy/upload client."""

import hashlib
import io
import json
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from services.drive_ops.cli import main as cli_main
from services.drive_ops.client import DriveOperator, DriveOpsError, FOLDER_MIME
from services.drive_ops.curriculum import build_folder_paths


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    @property
    def is_success(self):
        return 200 <= self.status_code < 300

    def json(self):
        return self._payload


class FakeDriveServer:
    """In-memory Google Drive v3 API simulator supporting folders, multipart, and resumable uploads."""

    def __init__(self, *, root_id="faculty-root", drive_id="shared-drive-1"):
        self.root_id = root_id
        self.drive_id = drive_id
        self.counter = 0
        self.files = {
            root_id: {
                "id": root_id,
                "name": "كلية الهندسة المعلوماتية",
                "mimeType": FOLDER_MIME,
                "parents": [drive_id],
                "driveId": drive_id,
                "trashed": False,
                "webViewLink": f"https://drive.invalid/folders/{root_id}",
            }
        }
        self.contents = {}
        self.calls = []
        self.transient_errors = []
        self.sessions = {}

    def _next_id(self, prefix):
        self.counter += 1
        return f"{prefix}-{self.counter}"

    def seed_folder(self, parent_id, name, folder_id=None):
        fid = folder_id or self._next_id("fld")
        self.files[fid] = {
            "id": fid,
            "name": name,
            "mimeType": FOLDER_MIME,
            "parents": [parent_id],
            "driveId": self.drive_id,
            "trashed": False,
            "webViewLink": f"https://drive.invalid/folders/{fid}",
        }
        return fid

    def seed_file(self, parent_id, name, body=b"seed-bytes", mime="application/pdf", file_id=None):
        fid = file_id or self._next_id("file")
        self.files[fid] = {
            "id": fid,
            "name": name,
            "mimeType": mime,
            "parents": [parent_id],
            "driveId": self.drive_id,
            "trashed": False,
            "size": str(len(body)),
            "sha256Checksum": hashlib.sha256(body).hexdigest(),
            "webViewLink": f"https://drive.invalid/file/d/{fid}",
        }
        self.contents[fid] = body
        return fid

    @staticmethod
    def _parse_multipart(content, content_type):
        boundary = content_type.split("boundary=")[1].encode()
        parts = content.split(b"--" + boundary)
        meta_raw = parts[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
        body = parts[2].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
        return json.loads(meta_raw.decode("utf-8")), body

    def request(self, method, url, *, headers=None, params=None, json=None, content=None, timeout=None):
        self.calls.append((method, url))
        if self.transient_errors:
            status = self.transient_errors.pop(0)
            return FakeResponse(status, {"error": {"code": status}})

        parsed = urlsplit(url)
        path = parsed.path

        if method == "PUT" and path.startswith("/upload-session/"):
            sid = path.rsplit("/", 1)[-1]
            session = self.sessions[sid]
            session["buf"].write(content)
            cr = headers.get("Content-Range", "")
            match = re.match(r"bytes (\d+)-(\d+)/(\d+)", cr)
            end = int(match.group(2)) + 1
            total = int(match.group(3))
            if end < total:
                return FakeResponse(308, {})
            body = session["buf"].getvalue()
            meta = session["metadata"]
            if session["replace_id"]:
                fid = session["replace_id"]
                item = self.files[fid]
                item["name"] = meta.get("name", item["name"])
                item["size"] = str(len(body))
                item["sha256Checksum"] = hashlib.sha256(body).hexdigest()
                self.contents[fid] = body
                return FakeResponse(200, item)
            fid = self._next_id("file")
            item = {
                "id": fid,
                "name": meta["name"],
                "parents": meta["parents"],
                "mimeType": meta["mimeType"],
                "driveId": self.drive_id,
                "trashed": False,
                "size": str(len(body)),
                "sha256Checksum": hashlib.sha256(body).hexdigest(),
                "webViewLink": f"https://drive.invalid/file/d/{fid}",
            }
            self.files[fid] = item
            self.contents[fid] = body
            return FakeResponse(201, item)

        if path == "/drive/v3/files" and method == "GET":
            q = (params or {}).get("q", "")
            parent_match = re.search(r"'([^']+)' in parents", q)
            parent = parent_match.group(1) if parent_match else self.root_id
            children = [
                f for f in self.files.values()
                if not f.get("trashed") and parent in (f.get("parents") or [])
            ]
            return FakeResponse(200, {"files": children})

        if path.startswith("/drive/v3/files/") and method == "GET":
            fid = path.rsplit("/", 1)[-1]
            item = self.files.get(fid)
            return FakeResponse(200, item) if item else FakeResponse(404, {"error": "not found"})

        if path == "/drive/v3/files" and method == "POST":
            name = json["name"]
            parents = json["parents"]
            fid = self._next_id("fld")
            item = {
                "id": fid,
                "name": name,
                "mimeType": json["mimeType"],
                "parents": parents,
                "driveId": self.drive_id,
                "trashed": False,
                "webViewLink": f"https://drive.invalid/folders/{fid}",
            }
            self.files[fid] = item
            return FakeResponse(201, item)

        if path.startswith("/upload/drive/v3/files") and method in {"POST", "PATCH"}:
            query = parse_qs(parsed.query)
            upload_type = (params or {}).get("uploadType") or (query.get("uploadType") or [""])[0]
            replace_id = path.rsplit("/", 1)[-1] if method == "PATCH" else None
            if upload_type == "resumable":
                sid = self._next_id("sess")
                self.sessions[sid] = {"metadata": json, "buf": io.BytesIO(), "replace_id": replace_id}
                return FakeResponse(200, {}, headers={"Location": f"https://upload.invalid/upload-session/{sid}"})
            meta, body = self._parse_multipart(content, headers["Content-Type"])
            if replace_id:
                item = self.files[replace_id]
                item["name"] = meta.get("name", item["name"])
                item["size"] = str(len(body))
                item["sha256Checksum"] = hashlib.sha256(body).hexdigest()
                self.contents[replace_id] = body
                return FakeResponse(200, item)
            fid = self._next_id("file")
            item = {
                "id": fid,
                "name": meta["name"],
                "parents": meta["parents"],
                "mimeType": meta["mimeType"],
                "driveId": self.drive_id,
                "trashed": False,
                "size": str(len(body)),
                "sha256Checksum": hashlib.sha256(body).hexdigest(),
                "webViewLink": f"https://drive.invalid/file/d/{fid}",
            }
            self.files[fid] = item
            self.contents[fid] = body
            return FakeResponse(201, item)

        raise AssertionError(f"Unhandled fake request: {method} {url}")


class DriveOpsTests(unittest.TestCase):
    def _operator(self, server, **kwargs):
        return DriveOperator(
            http_request=server.request,
            token_provider=lambda: "fake-token",
            sleep_fn=lambda _: None,
            **kwargs,
        )

    def test_rejects_reusing_faculty_readonly_or_overlapping_managed_drive(self):
        server = FakeDriveServer()
        managed_parent = server.seed_folder(server.root_id, "managed-copy-root", folder_id="managed-root")
        nested_inside_managed = server.seed_folder(managed_parent, "nested-managed", folder_id="nested-id")

        with TemporaryDirectory() as tmp:
            faculty_json = Path(tmp, "faculty.json")
            same_email_json = Path(tmp, "operator.json")
            creds = {
                "type": "service_account",
                "client_email": "faculty-reader@example.invalid",
                "private_key": "unused",
            }
            faculty_json.write_text(json.dumps(creds), encoding="utf-8")
            same_email_json.write_text(json.dumps(creds), encoding="utf-8")

            op_same_path = DriveOperator(
                credentials_path=str(faculty_json),
                faculty_readonly_credentials_path=str(faculty_json),
                http_request=server.request,
            )
            with self.assertRaisesRegex(DriveOpsError, "DRIVE_OPERATOR_REUSES_FACULTY_READONLY"):
                op_same_path._auth_header()

            op_same_email = DriveOperator(
                credentials_path=str(same_email_json),
                faculty_readonly_credentials_path=str(faculty_json),
                http_request=server.request,
            )
            with self.assertRaisesRegex(DriveOpsError, "DRIVE_OPERATOR_REUSES_FACULTY_READONLY"):
                op_same_email._auth_header()

        op_overlap = self._operator(server, excluded_folder_ids={"managed-root"})
        with self.assertRaisesRegex(DriveOpsError, "DRIVE_STORAGE_OVERLAP"):
            op_overlap.ensure_tree("managed-root", [("سنة اولى", "البرمجة 1")])
        with self.assertRaisesRegex(DriveOpsError, "DRIVE_STORAGE_OVERLAP"):
            op_overlap.ensure_tree(nested_inside_managed, [("سنة اولى",)])

    def test_ensure_folders_normalizes_arabic_names_is_idempotent_and_builds_full_tree(self):
        server = FakeDriveServer()
        # Seed "سنة أولى" with hamza; normalized matching must reuse it instead of creating "سنة اولى".
        first_year = server.seed_folder(server.root_id, "سنة أولى")
        server.seed_folder(first_year, "البرمجة 1")

        op = self._operator(server)
        paths = build_folder_paths("study", years=["سنة اولى"])

        dry = op.ensure_tree(server.root_id, paths, dry_run=True)
        self.assertEqual("dry_run", dry["status"])
        self.assertEqual(0, len([c for c in server.calls if c[0] != "GET"]))
        self.assertEqual(2, dry["folders_existing"])

        live = op.ensure_tree(server.root_id, paths, dry_run=False)
        self.assertEqual("completed", live["status"])
        self.assertGreater(live["folders_created"], 80)

        second_run = self._operator(server).ensure_tree(server.root_id, paths, dry_run=False)
        self.assertEqual(0, second_run["folders_created"])
        self.assertEqual(live["folders_created"] + 2, second_run["folders_existing"])

        # Full faculty tree (study + marks across all 5 years and 3 specializations)
        full_server = FakeDriveServer()
        full_paths = build_folder_paths("full", academic_years=["2025", "2026"])
        with TemporaryDirectory() as tmp:
            roots_out = Path(tmp, "roots_template.json")
            with redirect_stdout(io.StringIO()):
                code = cli_main(
                    ["ensure-folders", "--root-id", full_server.root_id, "--plan", "full", "--emit-roots-file", str(roots_out)],
                    operator=self._operator(full_server),
                )
            self.assertEqual(0, code)
            manifest = json.loads(roots_out.read_text(encoding="utf-8"))
            self.assertGreater(len(manifest["roots"]), 300)
            self.assertTrue(all(item["category"] in {"lecture", "slides", "exercise", "reference"} for item in manifest["roots"]))
            self.assertGreater(len(full_paths), 600)

    def test_upload_file_handles_conflicts_resumable_chunks_and_safety_checks(self):
        server = FakeDriveServer()
        target_id = server.seed_folder(server.root_id, "محاضرات")
        op = self._operator(server, chunk_size=3 * 1024 * 1024)

        with TemporaryDirectory() as tmp:
            pdf = Path(tmp, "lec1.pdf")
            pdf.write_bytes(b"%PDF-1.7\nlecture-one")

            # Missing & empty validation
            with self.assertRaisesRegex(DriveOpsError, "DRIVE_LOCAL_FILE_MISSING"):
                op.upload_file(Path(tmp, "missing.pdf"), folder_id=target_id)
            empty_file = Path(tmp, "empty.pdf")
            empty_file.write_bytes(b"")
            with self.assertRaisesRegex(DriveOpsError, "DRIVE_LOCAL_FILE_EMPTY"):
                op.upload_file(empty_file, folder_id=target_id)
            with self.assertRaisesRegex(DriveOpsError, "DRIVE_INVALID_FILENAME"):
                op.upload_file(pdf, folder_id=target_id, remote_name="../evil.pdf")

            # Dry run creates nothing remotely
            dry = op.upload_file(pdf, folder_id=target_id, dry_run=True)
            self.assertEqual("dry_run", dry["status"])
            self.assertEqual(0, len(server.contents))

            # Initial upload -> skip -> replace -> new_revision
            up1 = op.upload_file(pdf, folder_id=target_id)
            self.assertEqual("uploaded", up1["status"])
            first_id = up1["file_id"]

            skipped = op.upload_file(pdf, folder_id=target_id, on_conflict="skip")
            self.assertEqual("skipped", skipped["status"])
            self.assertEqual(first_id, skipped["file_id"])

            pdf.write_bytes(b"%PDF-1.7\nlecture-one-updated")
            replaced = op.upload_file(pdf, folder_id=target_id, on_conflict="replace")
            self.assertEqual("replaced", replaced["status"])
            self.assertEqual(first_id, replaced["file_id"])
            self.assertEqual(b"%PDF-1.7\nlecture-one-updated", server.contents[first_id])

            rev2 = op.upload_file(pdf, folder_id=target_id, on_conflict="new_revision")
            self.assertEqual("uploaded", rev2["status"])
            self.assertNotEqual(first_id, rev2["file_id"])

            # Large >5MB payload uses resumable chunked upload
            large_pdf = Path(tmp, "big.pdf")
            large_bytes = b"%PDF-1.7\n" + (b"A" * (6 * 1024 * 1024))
            large_pdf.write_bytes(large_bytes)
            large_res = op.upload_file(large_pdf, folder_id=target_id)
            self.assertEqual("uploaded", large_res["status"])
            self.assertEqual(large_bytes, server.contents[large_res["file_id"]])
            self.assertTrue(any(method == "PUT" for method, _ in server.calls))

    def test_upload_batch_directory_and_manifest_with_retries_and_report(self):
        server = FakeDriveServer()
        server.transient_errors = [429, 503]
        op = self._operator(server)

        with TemporaryDirectory() as tmp:
            src_dir = Path(tmp, "local_tree")
            (src_dir / "سنة اولى" / "البرمجة 1" / "محاضرات").mkdir(parents=True)
            (src_dir / "سنة اولى" / "البرمجة 1" / "محاضرات" / "01.pdf").write_bytes(b"%PDF-1.7 m1")
            (src_dir / "سنة اولى" / "البرمجة 1" / "دورات").mkdir(parents=True)
            (src_dir / "سنة اولى" / "البرمجة 1" / "دورات" / "2025.pdf").write_bytes(b"%PDF-1.7 d1")
            (src_dir / ".DS_Store").write_bytes(b"ignored")

            report = Path(tmp, "batch_report.json")
            res = op.upload_batch(
                root_id=server.root_id,
                source_dir=src_dir,
                report_path=report,
            )
            self.assertEqual("completed", res["status"])
            self.assertEqual(2, res["succeeded_count"])
            self.assertEqual(0, res["failed_count"])
            self.assertEqual(2, json.loads(report.read_text(encoding="utf-8"))["succeeded_count"])

            # Running again skips already-uploaded files
            res_skip = op.upload_batch(root_id=server.root_id, source_dir=src_dir, on_conflict="skip")
            self.assertEqual(2, res_skip["skipped_count"])

            # Manifest mode isolates individual missing-file errors without halting valid uploads
            good_extra = Path(tmp, "extra.txt")
            good_extra.write_text("notes", encoding="utf-8")
            manifest = Path(tmp, "manifest.json")
            manifest.write_text(
                json.dumps([
                    {"local_path": str(good_extra), "drive_path": "سنة اولى/البرمجة 1/ملحق"},
                    {"local_path": str(Path(tmp, "does-not-exist.pdf")), "drive_path": "سنة اولى/البرمجة 1/ملحق"},
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = cli_main(
                    ["upload-batch", "--root-id", server.root_id, "--manifest", str(manifest)],
                    operator=op,
                )
            self.assertEqual(1, code)
