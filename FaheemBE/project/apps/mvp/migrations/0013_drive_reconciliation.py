from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0012_publication_evidence")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE drive_files ADD COLUMN provider_path jsonb, ADD COLUMN provider_view_url text;
ALTER TABLE drive_scan_runs ADD COLUMN failure_count integer NOT NULL DEFAULT 0,
    ADD COLUMN error_code text, ADD COLUMN next_attempt_at timestamptz;
CREATE TABLE drive_rescan_requests (
    id uuid PRIMARY KEY,
    root_id varchar(128) NOT NULL REFERENCES faculty_roots(id),
    requested_by bigint NOT NULL REFERENCES telegram_admins(telegram_id),
    evidence_ref text NOT NULL,
    scan_id uuid REFERENCES drive_scan_runs(id),
    requested_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);
CREATE UNIQUE INDEX pending_drive_rescan ON drive_rescan_requests(root_id) WHERE completed_at IS NULL;
CREATE TABLE managed_copy_checks (
    kind text NOT NULL CHECK (kind IN ('marks', 'material')),
    reference text NOT NULL,
    provider_id varchar(128) NOT NULL,
    state text NOT NULL CHECK (state IN ('verified', 'unavailable', 'repaired')),
    checked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, reference)
);
CREATE TABLE retired_managed_files (
    provider_id varchar(128) PRIMARY KEY,
    retired_at timestamptz NOT NULL DEFAULT now(),
    deletion_verified_at timestamptz
);
""",
            reverse_sql="""
DROP TABLE retired_managed_files, managed_copy_checks, drive_rescan_requests;
ALTER TABLE drive_scan_runs DROP COLUMN next_attempt_at, DROP COLUMN error_code, DROP COLUMN failure_count;
ALTER TABLE drive_files DROP COLUMN provider_view_url, DROP COLUMN provider_path;
""",
        ),
    ]
