import base64
import hashlib
import hmac
from pathlib import Path

from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

from .. import reference
from ..support import Rejected, digest, encoded, seal, unseal


class CutoverTest(SimpleTestCase):
    def test_reads_existing_envelopes_and_rejects_altered_ciphertext(self):
        key = b"d" * 32
        iv = b"i" * 16
        plaintext = b'[8888,"/stats",null]'
        pad = PKCS7(128).padder()
        encrypt = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        cipher = encrypt.update(pad.update(plaintext) + pad.finalize()) + encrypt.finalize()
        payload = {"iv": base64.b64encode(iv).decode(), "value": base64.b64encode(cipher).decode(), "tag": ""}
        payload["mac"] = hmac.new(key, (payload["iv"] + payload["value"]).encode(), hashlib.sha256).hexdigest()
        legacy = base64.b64encode(encoded(payload).encode())
        with self.assertRaises(InvalidToken):
            unseal(legacy)
        with self.settings(MVP_PREVIOUS_APP_KEY="base64:" + base64.b64encode(key).decode()):
            self.assertEqual(plaintext, unseal(legacy))
            payload["value"] = base64.b64encode(b"x" * len(cipher)).decode()
            with self.assertRaises(InvalidToken):
                unseal(base64.b64encode(encoded(payload).encode()))
        self.assertEqual(plaintext, unseal(seal(plaintext)))

    def test_legacy_routes_and_commands_are_gated_by_default(self):
        self.assertEqual(404, self.client.get("/admin/").status_code)
        self.assertEqual(404, self.client.get("/api/v1/academic/records/").status_code)
        with self.assertRaises(CommandError):
            call_command("watch_marks")
        with self.assertRaises(CommandError):
            call_command("run_bot")

    def test_adopt_mvp_sql_targets_faheem_mvp_schema_and_core_tables(self):
        adopt_sql = Path(__file__).resolve().parents[5] / "deploy" / "adopt_mvp.sql"
        content = adopt_sql.read_text(encoding="utf-8")
        self.assertIn("CREATE SCHEMA faheem_mvp;", content)
        self.assertIn("BEGIN;", content)
        self.assertIn("COMMIT;", content)
        for table in (
            "study_years", "departments", "academic_years", "courses",
            "academic_records", "yearly_exam_identities", "publication_scopes",
            "current_grades", "derived_academic_states", "outbox_events",
            "student_accounts", "educational_materials",
        ):
            self.assertIn(f"ALTER TABLE public.{table} SET SCHEMA faheem_mvp;", content)

    def test_reference_preview_rejects_malformed_payloads_before_db(self):
        bad_catalogue = {
            "authority_ref": "ref-1",
            "calendar": [{"start_year": 2025, "sessions": [{"order": 1, "name": "الأولى"}]}],
            "departments": [{"code": "COMMON", "name": "عام"}],
            "courses": [
                {"code": "CS1", "name": "C1", "study_year": 1, "semester": 1, "departments": ["COMMON"], "aliases": [], "offerings": []},
                {"code": "CS1", "name": "C2", "study_year": 1, "semester": 1, "departments": ["COMMON"], "aliases": [], "offerings": []},
            ],
        }
        with self.assertRaises(Rejected):
            reference.preview_catalogue(bad_catalogue, digest(encoded(bad_catalogue)))
        with self.assertRaises(Rejected):
            reference.preview_roster({"start_year": 2025, "source_ref": "r1", "students": []}, "abc")
        with self.assertRaises(Rejected):
            reference.preview_enrollments({"source_ref": "e1", "assessments": []}, "abc")
