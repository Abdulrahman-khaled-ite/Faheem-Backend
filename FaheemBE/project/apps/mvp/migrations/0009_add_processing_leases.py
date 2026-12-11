from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0008_create_password_reset_requests')]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE processing_jobs ADD COLUMN lease_until timestamptz, ADD COLUMN next_attempt_at timestamptz,
    ADD COLUMN failure_count integer NOT NULL DEFAULT 0 CHECK (failure_count >= 0);
CREATE INDEX processing_pending_idx ON processing_jobs(scope_id, next_attempt_at)
    WHERE state IN ('queued', 'running', 'waiting_source');
""",
            reverse_sql="""
DROP INDEX processing_pending_idx;
            ALTER TABLE processing_jobs DROP COLUMN lease_until, DROP COLUMN next_attempt_at, DROP COLUMN failure_count
""",
        ),
    ]
