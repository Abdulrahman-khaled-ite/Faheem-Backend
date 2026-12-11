from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0024_retired_exam_identities")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE guide_requests ADD COLUMN assessment_scope_id bigint REFERENCES publication_scopes(id),
    ADD COLUMN review_minutes smallint CHECK (review_minutes BETWEEN 10 AND 180);
CREATE TABLE guide_assessment_sources (
    assessment_scope_id bigint REFERENCES publication_scopes(id),
    material_id uuid REFERENCES educational_materials(id),
    syllabus_section varchar(150) NOT NULL,
    approved_by bigint NOT NULL REFERENCES telegram_admins(telegram_id),
    evidence_ref text NOT NULL,
    approved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (assessment_scope_id,material_id)
);
""",
            reverse_sql="""
DROP TABLE guide_assessment_sources;
ALTER TABLE guide_requests DROP COLUMN review_minutes, DROP COLUMN assessment_scope_id;
""",
        ),
    ]
