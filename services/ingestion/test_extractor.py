import hashlib
import unittest
from copy import deepcopy

import pymupdf

from extractor import extract, validate_teaching_pdf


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


if __name__ == "__main__":
    unittest.main()
