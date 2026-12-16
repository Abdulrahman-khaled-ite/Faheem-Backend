from datetime import timedelta
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.utils.timezone import now
from redis import ConnectionError

from .. import ingestion, operations
from ..drive import DriveError
from ..publication import emit
from ..support import execute, insert, one
from ..telemetry import record_request_sample
from .test_publication import PublicationFixture


@skipUnless(connection.vendor == "postgresql", "Operational workflows require PostgreSQL")
class OperationalVisibilityTest(PublicationFixture, TestCase):
    def setUp(self):
        self.seed()

    def test_due_marks_dispatch_is_independent_of_drive_and_preserves_retry_history(self):
        self.observe("redis-recovery-fixture", 1)
        job = self.prepare()
        queue = Mock()
        drive = Mock()
        drive.metadata.side_effect = DriveError("private-provider-details")
        flags = {**settings.MVP_CONFIG, "official_ingestion": True, "ingestion_token": "fixture"}
        with self.settings(MVP_CONFIG=flags):
            operations.dispatch_marks(queue)
            self.assertEqual(job["id"], queue.eval.call_args.args[-1])
            ingestion.process_marks(job["id"], drive=drive)
            attempt = one("""
                SELECT state,reason,started_at,terminal_at FROM faheem_mvp.processing_attempts WHERE job_id=%s AND attempt=1
            """, (job["id"],))
            self.assertEqual("retry_scheduled", attempt["state"])
            self.assertEqual("DRIVE_PROVIDER_UNAVAILABLE", attempt["reason"])
            self.assertTrue(attempt["started_at"] <= attempt["terminal_at"])
            queue.reset_mock()
            operations.dispatch_marks(queue)
            queue.eval.assert_not_called()
            execute("UPDATE faheem_mvp.processing_jobs SET next_attempt_at=now()-interval '1 minute' WHERE id=%s", (job["id"],))
            operations.dispatch_marks(queue)
            self.assertEqual(job["id"], queue.eval.call_args.args[-1])
            self.observe("redis-recovery-correction", 2)
            drive.reset_mock()
            ingestion.process_marks(job["id"], drive=drive)
            drive.metadata.assert_not_called()
        self.assertEqual([], self.grades())
        self.assertEqual("superseded", one("SELECT state FROM faheem_mvp.processing_jobs WHERE id=%s", (job["id"],))["state"])

    def test_watchdog_alerts_once_per_incident_and_closes_recovered_signals(self):
        emit("AcademicPolicyActivated", "delayed-fixture", {"record_ids": []}, now() - timedelta(hours=2))
        flags = {**settings.MVP_CONFIG, "ops_outbox_lag_seconds": 60}
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.operations.queue_connection", side_effect=ConnectionError):
            operations.monitor_operations()
            operations.monitor_operations()
            incidents = {row["code"] for row in operations.operational_metrics()["open_incidents"]}
            self.assertEqual({"OUTBOX_BACKLOG", "QUEUE_UNAVAILABLE"}, incidents)
            self.assertEqual(2, self.events("AdministrativeNotificationRequired"))
        execute("UPDATE faheem_mvp.outbox_events SET delivered_at=now() WHERE effect_key='delayed-fixture'")
        redis = Mock()
        redis.llen.return_value = 0
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.operations.queue_connection", return_value=redis):
            operations.monitor_operations()
            self.assertEqual([], operations.operational_metrics()["open_incidents"])
            emit("AcademicPolicyActivated", "delayed-again-fixture", {"record_ids": []}, now() - timedelta(hours=2))
            operations.monitor_operations()
        self.assertEqual(3, self.events("AdministrativeNotificationRequired"))

    def test_latency_uses_parameterized_routes_and_p95_p99_samples(self):
        flags = {**settings.MVP_CONFIG, "request_telemetry": True, "telemetry_sample_every": 1}
        with self.settings(MVP_CONFIG=flags), self.assertLogs("faheem.requests", level="INFO") as logs:
            response = self.client.get("/api/v1/student/results?token=sample-secret", HTTP_X_REQUEST_ID="supplied-id")
        self.assertEqual(401, response.status_code)
        self.assertNotEqual("supplied-id", response["X-Request-ID"])
        self.assertNotIn("sample-secret", logs.output[0])
        first = one("SELECT route,status FROM faheem_mvp.request_latency_samples")
        self.assertEqual({"route": "api/v1/student/results", "status": 401}, first)
        for value in (20, 40, 100):
            record_request_sample("fixture", 200, value)
        metrics = operations.operational_metrics()
        summary = next(row for row in metrics["request_latency_last_hour"] if row["route"] == "fixture")
        self.assertEqual((3, 94.0, 98.8), (summary["samples"], summary["p95_ms"], summary["p99_ms"]))

    def test_retention_ages_readable_audit_and_preserves_recovery_decisions(self):
        past = now() - timedelta(days=95)
        for action in ("material_withdrawn", "admin_user_list_read"):
            insert("security_audit", {"action": action, "actor_id": 1, "subject_ref": "fixture-material",
                                     "evidence_ref": "review-ticket", "created_at": past})
        insert("request_latency_samples", {"observed_at": past, "route": "fixture", "status": 200, "elapsed_ms": 10})
        operations.run_retention()
        self.assertIsNone(one("SELECT 1 FROM faheem_mvp.security_audit WHERE created_at<%s", (now() - timedelta(days=90),)))
        self.assertIsNone(one("SELECT 1 FROM faheem_mvp.request_latency_samples WHERE route='fixture'"))
        retained = operations.recovery_evidence("fixture-material")
        self.assertEqual(["material_withdrawn"], [row["action"] for row in retained])
        self.assertEqual("review-ticket", retained[0]["evidence_ref"])

    def test_s12_isolation_permissions_ready_health_and_graceful_degradation(self):
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[5]
        perms = (repo_root / "deploy" / "permissions.sql").read_text(encoding="utf-8")
        self.assertIn("GRANT INSERT ON security_audit, outbox_events, telegram_updates TO faheem_web", perms)
        self.assertNotIn("UPDATE ON security_audit", perms)
        self.assertNotIn("DELETE ON security_audit", perms)

        self.assertEqual(200, self.client.get("/up").status_code)
        self.assertEqual(200, self.client.get("/api/v1/health/ready").status_code)
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "recovery_hold": True}):
            self.assertEqual(200, self.client.get("/up").status_code)
            self.assertEqual(503, self.client.get("/api/v1/health/ready").status_code)

        self.observe("s12-degrade", 1)
        job = self.prepare()
        self.assertEqual("published", self.finish(job, [self.row(1, 77)]))
        metrics = operations.operational_metrics()
        for key in ("drive_sync_lag_last_day", "derived_state_stale_total", "outbox_pending_age_seconds",
                    "operations_last_day", "open_incidents", "request_latency_last_hour"):
            self.assertIn(key, metrics)
        self.assertIn("mean_attempt_seconds_24h", metrics["operations_last_day"])
        self.assertIn("rows_excluded_24h", metrics["operations_last_day"])
