import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.conf import settings
from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings

from .. import ingestion, operations, publication
from ..identity import _new_session
from ..support import digest, encoded, execute, insert, one, query, unseal
from .test_publication import PublicationFixture


def run_crashing_worker():
    fixture = json.load(sys.stdin)
    connection.settings_dict["NAME"] = fixture["database"]
    drive = Mock()
    drive.metadata.return_value = {"version": "1", "mimeType": "application/pdf", "parents": ["test-root"], "trashed": False}
    drive.verified_copy.return_value = True
    emit = publication.emit

    manifests = {}

    def extract(url, path, secret, payload, *, timeout):
        if fixture["after_commit"]:
            raise AssertionError("The recovered worker should reuse its verified extraction artifact.")
        if path == "/v1/extract/jobs":
            result = {key: payload[key] for key in (
                "schema_version", "job_id", "attempt", "correlation_id", "profile_id", "profile_digest",
                "revision_id", "pdf_digest",
            )}
            result.update(context_verified=True, page_context=[PublicationFixture.context],
                          rows=[PublicationFixture.row(1, 89), PublicationFixture.row(2, None)])
            raw = encoded(result).encode()
            art_digest = digest(raw)
            manifests[payload["correlation_id"]] = raw
            return Mock(status_code=202, json=Mock(return_value={
                "schema_version": "1.0", "job_id": payload["job_id"], "attempt": payload["attempt"],
                "correlation_id": payload["correlation_id"], "status": "completed", "sequence": 3,
                "artifact_ref": "crash-art-1", "artifact_digest": art_digest,
            }))
        if path == "/v1/extract/artifact":
            return Mock(status_code=200, content=manifests[payload["correlation_id"]])
        raise AssertionError(f"Unexpected endpoint {path}")

    def interrupt(event_type, *args, **kwargs):
        emit(event_type, *args, **kwargs)
        if event_type == "MarksPublicationCommitted":
            if not fixture["after_commit"]:
                os._exit(81)
            transaction.on_commit(lambda: os._exit(82))

    with override_settings(MVP_PRIVATE_ROOT=Path(fixture["private_root"]), MVP_CONFIG={
        **settings.MVP_CONFIG, "official_ingestion": True, "ingestion_token": "synthetic-crash-fixture",
    }), patch.object(ingestion, "request_json", side_effect=extract), patch.object(publication, "emit", side_effect=interrupt):
        ingestion.process_marks(fixture["job"], drive)
    raise SystemExit("The worker finished without reaching the intended crash point.")


@skipUnless(connection.vendor == "postgresql", "Publication crash recovery needs PostgreSQL")
class PublicationCrashTest(PublicationFixture, TransactionTestCase):
    def tearDown(self):
        execute("""
            TRUNCATE faheem_mvp.academic_years, faheem_mvp.courses, faheem_mvp.parser_profiles,
                     faheem_mvp.academic_records, faheem_mvp.outbox_events, faheem_mvp.student_accounts CASCADE
        """)
        super().tearDown()

    def crash(self, job, private_root, *, after_commit):
        process = subprocess.run(
            [sys.executable, "-c", "import django; django.setup(); "
             "from apps.mvp.tests.test_publication_crash import run_crashing_worker; run_crashing_worker()"],
            cwd=settings.BASE_DIR,
            input=json.dumps({"database": connection.settings_dict["NAME"], "job": job["id"],
                              "private_root": str(private_root), "after_commit": after_commit}),
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(82 if after_commit else 81, process.returncode, process.stderr)

    def test_s7_worker_crashes_around_commit_and_replays_only_the_pending_effect(self):
        self.seed()
        prior_revision, _ = self.observe("prior-faculty-pdf", 1)
        self.assertEqual("published", self.finish(self.prepare(), [self.row(1, 71), self.row(2, 76)]))
        operations.dispatch_events()
        account = insert("student_accounts", {"phone": "0912345680", "display_name": "Fixture",
                         "phone_evidence_ref": "synthetic", "password_hash": "unused"}, returning="id")
        insert("academic_account_links", {"account_id": account, "academic_record_id": self.records[1], "evidence_ref": "synthetic"})
        token = _new_session(account)
        correction_revision, _ = self.observe("corrected-faculty-pdf", 2)
        body = b"%PDF-1.7 synthetic crash fixture"
        snapshot = str(uuid4())
        execute("UPDATE faheem_mvp.source_revisions SET digest=%s,byte_size=%s,snapshot_ref=%s WHERE id=%s",
                (digest(body), len(body), snapshot, correction_revision))
        job = self.prepare()

        def current_result():
            response = self.client.get("/api/v1/student/results", HTTP_AUTHORIZATION=f"Bearer {token}")
            self.assertEqual(200, response.status_code)
            return response.json()

        with TemporaryDirectory() as directory, self.settings(MVP_CONFIG={
            **settings.MVP_CONFIG, "academic_reads": True, "official_ingestion": True,
        }), override_settings(MVP_PRIVATE_ROOT=Path(directory)):
            snapshots = Path(directory) / "snapshots"
            snapshots.mkdir()
            (snapshots / f"{snapshot}.pdf").write_bytes(body)
            self.crash(job, directory, after_commit=False)
            before = current_result()["attempts"][0]
            self.assertEqual((71, 1, "updating"), (before["final_mark"], before["version"], before["phase"]))
            self.assertEqual("running", operations.operation_status(job["id"])["state"])
            self.assertEqual(1, self.events("MarksPublicationCommitted"))
            self.assertIsNone(one("SELECT revoked_at FROM faheem_mvp.managed_copies WHERE revision_id=%s",
                                  (prior_revision,))["revoked_at"])

            execute("UPDATE faheem_mvp.processing_jobs SET lease_until=now()-interval '1 second' WHERE id=%s", (job["id"],))
            self.crash(job, directory, after_commit=True)
            visible = current_result()
            after = visible["attempts"][0]
            self.assertEqual((89, 2, "published"), (after["final_mark"], after["version"], after["phase"]))
            self.assertEqual("pending", visible["evaluation"]["state"])
            self.assertIsNotNone(visible["evaluation"]["previous_result"])
            self.assertEqual([(89, 2, correction_revision), (76, 1, prior_revision)],
                             [(grade["final_mark"], grade["publication_version"], grade["source_revision_id"]) for grade in self.grades()])
            evidence = one("""
                SELECT digest FROM faheem_mvp.processing_artifacts WHERE job_id=%s AND attempt=2
            """, (job["id"],))
            artifact = ingestion.artifact_path(job["id"], 2, evidence["digest"])
            self.assertEqual(1, json.loads(unseal(artifact.read_bytes()))["origin_attempt"])
            self.assertEqual([{"state": "interrupted"}, {"state": "published"}], query("""
                SELECT state FROM faheem_mvp.processing_attempts WHERE job_id=%s ORDER BY attempt
            """, (job["id"],)))
            self.assertIsNotNone(one("SELECT revoked_at FROM faheem_mvp.managed_copies WHERE revision_id=%s",
                                     (prior_revision,))["revoked_at"])
            effect = f"publication:{self.scope}:2"
            self.assertIsNone(one("SELECT delivered_at FROM faheem_mvp.outbox_events WHERE effect_key=%s", (effect,))["delivered_at"])
            replayed_drive = Mock()
            ingestion.process_marks(job["id"], replayed_drive)
            replayed_drive.metadata.assert_not_called()
            operations.dispatch_events()
            operations.dispatch_events()
            self.assertEqual("current", current_result()["evaluation"]["state"])
            self.assertEqual(2, self.events("MarksPublicationCommitted"))
            self.assertEqual(1, one("""
                SELECT count(*) AS total FROM faheem_mvp.consumer_receipts r
                JOIN faheem_mvp.outbox_events e ON e.id=r.event_id WHERE e.effect_key=%s
            """, (effect,))["total"])
