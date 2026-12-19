import base64
import hashlib
import hmac
import json
import os
import threading
import time
import unittest
from copy import deepcopy
from http.server import HTTPServer
from secrets import token_hex
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pymupdf

from extractor import extract, validate_teaching_pdf
import server
from services.service_auth import response_signature


def sample(first_title="Course CS01", pages=2, *, shifts=None):
    with pymupdf.open() as document:
        for number in range(pages):
            page = document.new_page(width=550, height=300)
            shift = shifts[number] if shifts else 0
            for point, text in [
                ((20, 20), first_title if number == 0 else "Course CS01"),
                ((20, 40), "2025-2026"),
                ((20, 60), "Session 1"),
                ((300, 80), "Official final"),
                ((390, 80), "Seat"),
                ((22, 109), "123"),
                ((110, 109), "Synthetic Student"),
                ((310, 109), "0" if number == 0 else "74"),
                ((410, 109), "99"),
            ]:
                page.insert_text((point[0] + shift, point[1]), text, fontsize=10)
        return document.tobytes()


PROFILE = {
    "context": {
        "course": {"text": "Course CS01", "rect": [15, 8, 150, 24]},
        "calendar_year": {"text": "2025-2026", "rect": [15, 28, 150, 44]},
        "session": {"text": "Session 1", "rect": [15, 48, 150, 64]},
        "final_column": {"text": "Official final", "rect": [295, 68, 373, 84]},
    },
    "body": [20, 90, 450, 150],
    "row_height": 30,
    "columns": {"exam_number": [20, 100], "name": [105, 295], "final": [300, 370]},
}


class DigitalMarksTests(unittest.TestCase):
    def test_only_one_approved_layout_must_match_all_pages(self):
        shifted = deepcopy(PROFILE)
        for field in shifted["context"].values():
            field["rect"][0] += 60
            field["rect"][2] += 60
        shifted["body"][0] += 60
        shifted["body"][2] += 60
        shifted["columns"] = {key: [left + 60, right + 60] for key, (left, right) in shifted["columns"].items()}
        alternatives = {"layouts": {"legacy": PROFILE, "shifted": shifted}}
        data = sample(shifts=[60, 60])
        manifest = {"pdf_digest": hashlib.sha256(data).hexdigest()}
        result = extract(manifest, alternatives, data)
        self.assertEqual("shifted", result["layout_id"])
        self.assertEqual([0, 74], [row["mark"] for row in result["rows"]])
        mixed = sample(shifts=[0, 60])
        result = extract({"pdf_digest": hashlib.sha256(mixed).hexdigest()}, alternatives, mixed)
        self.assertEqual((False, []), (result["context_verified"], result["rows"]))
        alternatives["layouts"]["ambiguous"] = shifted
        result = extract(manifest, alternatives, data)
        self.assertEqual((False, []), (result["context_verified"], result["rows"]))

    def test_final_header_must_be_aligned_with_the_final_value_column(self):
        wrong_column = deepcopy(PROFILE)
        wrong_column["columns"]["final"] = [390, 441]
        data = sample()
        result = extract({"pdf_digest": hashlib.sha256(data).hexdigest()}, wrong_column, data)
        self.assertEqual((False, []), (result["context_verified"], result["rows"]))

    def test_ac_01_official_column_zero_and_page_references(self):
        data = sample()
        result = extract({"pdf_digest": hashlib.sha256(data).hexdigest()}, PROFILE, data)
        self.assertTrue(result["context_verified"])
        self.assertEqual([0, 74], [row["mark"] for row in result["rows"]])
        self.assertEqual(["page:1/row:1", "page:2/row:1"], [row["row_ref"] for row in result["rows"]])

    def test_ac_06_wrong_context_blocks_all_rows(self):
        data = sample("Other course")
        result = extract({"pdf_digest": hashlib.sha256(data).hexdigest()}, PROFILE, data)
        self.assertEqual((False, []), (result["context_verified"], result["rows"]))

    def test_tampered_snapshot_fails_integrity(self):
        with self.assertRaisesRegex(ValueError, "ARTIFACT_INTEGRITY_FAILED"):
            extract({"pdf_digest": "0" * 64}, PROFILE, sample())

    def test_teaching_validator_requires_exact_digest_and_rejects_attachments(self):
        data = sample()
        checksum = hashlib.sha256(data).hexdigest()
        self.assertEqual({"safe": True, "pdf_digest": checksum}, validate_teaching_pdf(checksum, data))
        with pymupdf.open(stream=data, filetype="pdf") as document:
            document.embfile_add("synthetic.txt", b"Attachment")
            attached = document.tobytes()
        with self.assertRaisesRegex(ValueError, "TEACHING_PDF_UNSAFE"):
            validate_teaching_pdf(hashlib.sha256(attached).hexdigest(), attached)

    def test_image_only_and_repeated_header_classification_with_document_summary(self):
        from extractor import text_key

        self.assertEqual("احمد الاحصاء 123", text_key("أحمد  الاحـصاء  ١٢٣"))
        with pymupdf.open() as document:
            document.new_page(width=550, height=300)
            image_only = document.tobytes()
        blocked = extract({"pdf_digest": hashlib.sha256(image_only).hexdigest()}, PROFILE, image_only)
        self.assertFalse(blocked["context_verified"])
        self.assertEqual([], blocked["rows"])
        self.assertEqual("IMAGE_ONLY_PDF_UNSUPPORTED", blocked["document_summary"]["failure_reason"])
        self.assertFalse(blocked["document_summary"]["text_layer"])

        with pymupdf.open() as document:
            for number in range(2):
                page = document.new_page(width=550, height=300)
                for point, text in [
                    ((20, 20), "Course CS01"), ((20, 40), "2025-2026"),
                    ((20, 60), "Session 1"), ((300, 80), "Official final"),
                    ((22, 109), "Exam"), ((110, 109), "Student Name"), ((310, 109), "Official final"),
                    ((22, 139), "123"), ((110, 139), "Synthetic Student"), ((310, 139), "85" if number == 0 else "bad"),
                ]:
                    page.insert_text(point, text, fontsize=10)
            pdf = document.tobytes()
        result = extract({"pdf_digest": hashlib.sha256(pdf).hexdigest()}, PROFILE, pdf)
        self.assertTrue(result["context_verified"])
        self.assertEqual([85, None], [row["mark"] for row in result["rows"]])
        self.assertEqual("unreadable", result["rows"][1]["state"])
        self.assertEqual(2, result["document_summary"]["repeated_headers"])
        self.assertEqual(1, result["document_summary"]["rows_valid"])
        self.assertEqual(1, result["document_summary"]["rows_unreadable"])

    def test_q197_async_job_status_and_artifact_endpoints(self):
        token = "synthetic-q197-test-token"
        previous_token = os.environ.get("FAHEEM_INGESTION_TOKEN")
        os.environ["FAHEEM_INGESTION_TOKEN"] = token
        httpd = HTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{httpd.server_port}"

            def post(path, payload):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                ts, nonce = str(int(time.time())), token_hex(16)
                digest = hashlib.sha256(raw).hexdigest()
                sig = hmac.digest(token.encode(), f"faheem-v1:request:POST:{path}:{ts}:{nonce}:{digest}".encode(), "sha256").hex()
                req = Request(base + path, data=raw, method="POST", headers={
                    "Authorization": f"Faheem-v1 {ts}.{nonce}.{sig}", "Content-Type": "application/json",
                })
                try:
                    with urlopen(req, timeout=5) as resp:
                        body = resp.read()
                        expected = response_signature(token, path, nonce, resp.status, body)
                        self.assertEqual(expected, resp.headers["X-Faheem-Response-Signature"])
                        return resp.status, body
                except HTTPError as err:
                    return err.code, err.read()

            with self.assertRaises(HTTPError) as unsigned_err:
                urlopen(Request(base + "/v1/extract/jobs", data=b"{}", method="POST"), timeout=5)
            self.assertEqual(403, unsigned_err.exception.code)

            pdf = sample()
            pdf_digest = hashlib.sha256(pdf).hexdigest()
            profile_digest = hashlib.sha256(json.dumps(PROFILE, separators=(",", ":")).encode()).hexdigest()
            start_payload = {
                "schema_version": "1.0", "job_id": "job-q197-1", "attempt": 1,
                "correlation_id": "corr-1", "revision_id": 11, "profile_id": "p1",
                "profile_digest": profile_digest, "pdf_digest": pdf_digest,
                "profile": PROFILE, "pdf": base64.b64encode(pdf).decode("ascii"),
            }
            st, body = post("/v1/extract/jobs", start_payload)
            self.assertEqual(202, st)
            self.assertEqual("corr-1", json.loads(body)["correlation_id"])

            # Idempotent replay returns 202; mismatched correlation returns 409.
            st2, _ = post("/v1/extract/jobs", start_payload)
            self.assertEqual(202, st2)
            conflict_status, _ = post("/v1/extract/jobs", {**start_payload, "correlation_id": "corr-other"})
            self.assertEqual(409, conflict_status)

            status_data = None
            for _ in range(40):
                st_code, st_body = post("/v1/extract/status", {
                    "schema_version": "1.0", "job_id": "job-q197-1", "attempt": 1, "correlation_id": "corr-1",
                })
                self.assertEqual(200, st_code)
                status_data = json.loads(st_body)
                if status_data["status"] == "completed":
                    break
                time.sleep(0.05)
            self.assertIsNotNone(status_data)
            self.assertEqual("completed", status_data["status"])

            art_code, art_bytes = post("/v1/extract/artifact", {
                "schema_version": "1.0", "job_id": "job-q197-1", "attempt": 1, "correlation_id": "corr-1",
                "artifact_ref": status_data["artifact_ref"], "artifact_digest": status_data["artifact_digest"],
            })
            self.assertEqual(200, art_code)
            self.assertEqual(status_data["artifact_digest"], hashlib.sha256(art_bytes).hexdigest())
            manifest = json.loads(art_bytes)
            self.assertEqual("corr-1", manifest["correlation_id"])
            self.assertEqual(profile_digest, manifest["profile_digest"])
            self.assertTrue(manifest["context_verified"])
            self.assertEqual([0, 74], [row["mark"] for row in manifest["rows"]])
        finally:
            httpd.shutdown()
            httpd.server_close()
            if previous_token is None:
                os.environ.pop("FAHEEM_INGESTION_TOKEN", None)
            else:
                os.environ["FAHEEM_INGESTION_TOKEN"] = previous_token

    def test_u09_blocks_unapproved_ocr_multi_scope_empty_body_and_unapproved_components(self):
        data = sample()
        manifest = {"pdf_digest": hashlib.sha256(data).hexdigest()}
        with self.assertRaisesRegex(ValueError, "UNSUPPORTED_CORPUS_MODE"):
            extract(manifest, {**PROFILE, "ocr": True}, data)
        with self.assertRaisesRegex(ValueError, "UNSUPPORTED_CORPUS_MODE"):
            extract(manifest, {**PROFILE, "multi_scope": True}, data)

        with_comp = deepcopy(PROFILE)
        with_comp["columns"]["written"] = [375, 445]
        with_comp["allowed_components"] = ["lab"]
        with self.assertRaisesRegex(ValueError, "UNAPPROVED_COMPONENT_COLUMN"):
            extract(manifest, with_comp, data)

        with_comp["allowed_components"] = ["written"]
        comp_ok = extract(manifest, with_comp, data)
        self.assertTrue(comp_ok["context_verified"])
        self.assertEqual([{"written": 99}, {"written": 99}], [row["components"] for row in comp_ok["rows"]])

        # PDF with valid digital context headers but 0 words inside body must stay blocked (never accepted with 0 rows).
        with pymupdf.open() as document:
            page = document.new_page(width=550, height=300)
            for point, text in [
                ((20, 20), "Course CS01"), ((20, 40), "2025-2026"),
                ((20, 60), "Session 1"), ((300, 80), "Official final"),
            ]:
                page.insert_text(point, text, fontsize=10)
            headers_only = document.tobytes()
        blocked = extract({"pdf_digest": hashlib.sha256(headers_only).hexdigest()}, PROFILE, headers_only)
        self.assertFalse(blocked["context_verified"])
        self.assertEqual([], blocked["rows"])
        self.assertEqual("NO_ROWS_EXTRACTED", blocked["document_summary"]["failure_reason"])


if __name__ == "__main__":
    unittest.main()
