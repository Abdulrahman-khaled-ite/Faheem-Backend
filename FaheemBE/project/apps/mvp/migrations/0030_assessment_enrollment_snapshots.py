from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0029_processing_layout_evidence")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE assessment_enrollment_snapshots (
    scope_id bigint REFERENCES publication_scopes(id),
    version bigint NOT NULL CHECK (version > 0),
    snapshot_digest char(64) NOT NULL,
    evidence_ref text NOT NULL,
    student_count integer NOT NULL CHECK (student_count >= 0),
    accepted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (scope_id,version)
);
""",
            reverse_sql="DROP TABLE assessment_enrollment_snapshots;",
        ),
    ]
