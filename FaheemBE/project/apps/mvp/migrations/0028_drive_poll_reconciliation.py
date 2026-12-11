from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0027_operational_visibility")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE drive_scan_runs ADD COLUMN reconcile_after_id bigint NOT NULL DEFAULT 0;
CREATE INDEX drive_files_root_reconciliation ON drive_files (root_id,id)
    WHERE availability IN ('available','unavailable');
CREATE TABLE drive_file_dispositions (
    root_id varchar(128) NOT NULL REFERENCES faculty_roots(id),
    provider_id varchar(128) NOT NULL,
    reason text NOT NULL CHECK (reason IN ('UNSUPPORTED_MIME_TYPE','INVALID_PDF')),
    observed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (root_id, provider_id)
);
CREATE INDEX drive_file_dispositions_retention ON drive_file_dispositions (observed_at);
""",
            reverse_sql="""
DROP TABLE drive_file_dispositions;
DROP INDEX drive_files_root_reconciliation;
ALTER TABLE drive_scan_runs DROP COLUMN reconcile_after_id;
""",
        ),
    ]
