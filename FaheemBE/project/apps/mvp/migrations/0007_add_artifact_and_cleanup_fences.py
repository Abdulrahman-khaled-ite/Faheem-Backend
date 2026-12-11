from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0006_create_claim_invitations')]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE publication_scopes ADD CONSTRAINT publication_scope_calendar_key UNIQUE (id, academic_year_id);
ALTER TABLE faculty_roots ADD CONSTRAINT faculty_root_scope_calendar_fk
    FOREIGN KEY (scope_id, academic_year_id) REFERENCES publication_scopes(id, academic_year_id);
ALTER TABLE managed_copies ADD COLUMN deletion_verified_at timestamptz;
ALTER TABLE educational_materials ADD COLUMN deletion_verified_at timestamptz;
ALTER TABLE source_revisions ADD COLUMN snapshot_deleted_at timestamptz;
CREATE TABLE processing_artifacts (
    job_id uuid, attempt integer, digest char(64), source_digest char(64) NOT NULL,
    schema_version text NOT NULL CHECK (schema_version = '1.0'), expires_at timestamptz NOT NULL,
    deleted_at timestamptz, PRIMARY KEY (job_id, attempt, digest),
    FOREIGN KEY (job_id, attempt) REFERENCES processing_attempts(job_id, attempt)
);
""",
            reverse_sql="""
DROP TABLE processing_artifacts;
            ALTER TABLE source_revisions DROP COLUMN snapshot_deleted_at;
            ALTER TABLE educational_materials DROP COLUMN deletion_verified_at;
            ALTER TABLE managed_copies DROP COLUMN deletion_verified_at;
            ALTER TABLE faculty_roots DROP CONSTRAINT faculty_root_scope_calendar_fk;
            ALTER TABLE publication_scopes DROP CONSTRAINT publication_scope_calendar_key
""",
        ),
    ]
