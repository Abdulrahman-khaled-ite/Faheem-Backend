from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0026_contribution_scan_receipts")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE processing_attempts ADD COLUMN started_at timestamptz, ADD COLUMN reason text;
ALTER TABLE derived_academic_states ADD COLUMN invalidated_at timestamptz NOT NULL DEFAULT now();
CREATE INDEX processing_dispatch_idx ON processing_jobs (updated_at,id)
    WHERE state IN ('queued','running','waiting_source');
CREATE INDEX successful_drive_scan_idx ON drive_scan_runs (root_id,completed_at DESC)
    WHERE state='completed';
CREATE INDEX security_audit_retention_idx ON security_audit (created_at);
CREATE TABLE recovery_decision_evidence (
    audit_id bigint PRIMARY KEY,
    action text NOT NULL,
    actor_id bigint,
    subject_ref text NOT NULL,
    evidence_ref text,
    recorded_at timestamptz NOT NULL
);
CREATE TABLE operational_incidents (
    id uuid PRIMARY KEY,
    code varchar(64) NOT NULL,
    observed_count integer NOT NULL CHECK (observed_count > 0),
    opened_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz
);
CREATE UNIQUE INDEX one_open_operational_incident ON operational_incidents (code) WHERE closed_at IS NULL;
CREATE TABLE request_latency_samples (
    observed_at timestamptz NOT NULL DEFAULT now(),
    route varchar(150) NOT NULL,
    status smallint NOT NULL CHECK (status BETWEEN 100 AND 599),
    elapsed_ms integer NOT NULL CHECK (elapsed_ms >= 0)
);
CREATE INDEX request_latency_samples_window ON request_latency_samples (observed_at);
""",
            reverse_sql="""
INSERT INTO security_audit (id,action,actor_id,subject_ref,evidence_ref,created_at)
SELECT audit_id,action,actor_id,subject_ref,evidence_ref,recorded_at FROM recovery_decision_evidence
ON CONFLICT (id) DO NOTHING;
DROP TABLE request_latency_samples, operational_incidents, recovery_decision_evidence;
DROP INDEX security_audit_retention_idx, successful_drive_scan_idx, processing_dispatch_idx;
ALTER TABLE processing_attempts DROP COLUMN started_at, DROP COLUMN reason;
ALTER TABLE derived_academic_states DROP COLUMN invalidated_at;
""",
        ),
    ]
