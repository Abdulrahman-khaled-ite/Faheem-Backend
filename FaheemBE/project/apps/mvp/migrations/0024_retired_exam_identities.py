from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0023_telegram_onboarding")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE retired_yearly_exam_identities (
    academic_year_id bigint REFERENCES academic_years(id),
    exam_number varchar(32) CHECK (exam_number ~ '^[0-9]+$'),
    canonical_record_id bigint NOT NULL REFERENCES academic_records(id),
    retired_by bigint NOT NULL REFERENCES telegram_admins(telegram_id),
    evidence_ref text NOT NULL,
    retired_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (academic_year_id,exam_number)
);
""",
            reverse_sql="DROP TABLE retired_yearly_exam_identities",
        ),
    ]
