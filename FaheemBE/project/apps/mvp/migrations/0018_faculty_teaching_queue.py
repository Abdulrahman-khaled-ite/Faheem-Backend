from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0017_teaching_archive_and_guide_trace")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE faculty_material_jobs (
    observation_id bigint PRIMARY KEY REFERENCES source_metadata_observations(id),
    state text NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued','running','published','superseded','blocked')),
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    reason text,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX eligible_faculty_teaching_jobs ON faculty_material_jobs(next_attempt_at)
    WHERE state IN ('queued','running');
""",
            reverse_sql="DROP TABLE faculty_material_jobs;",
        ),
    ]
