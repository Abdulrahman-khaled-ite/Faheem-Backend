from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0044_s06_policy_governance_and_year_override')]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE study_tips ALTER COLUMN academic_year_id DROP NOT NULL;

ALTER TABLE contributions
    ADD COLUMN IF NOT EXISTS attribution_consent boolean NOT NULL DEFAULT true;

ALTER TABLE course_resources
    ADD COLUMN IF NOT EXISTS account_id bigint REFERENCES student_accounts(id),
    ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT 'published'
        CHECK (state IN ('submitted', 'published', 'rejected', 'withdrawn')),
    ADD COLUMN IF NOT EXISTS setup_steps jsonb NOT NULL DEFAULT '[]',
    ADD COLUMN IF NOT EXISTS software_attachment_id uuid REFERENCES contributions(id),
    ADD COLUMN IF NOT EXISTS zanqa_section text
        CHECK (zanqa_section IN ('experiences', 'notes', 'key_files', 'past_questions', 'concepts')),
    ADD COLUMN IF NOT EXISTS revision_day smallint CHECK (revision_day BETWEEN 1 AND 3),
    ADD COLUMN IF NOT EXISTS reviewed_by bigint,
    ADD COLUMN IF NOT EXISTS academic_year_id bigint REFERENCES academic_years(id);
""",
            reverse_sql="""
ALTER TABLE course_resources
    DROP COLUMN IF EXISTS academic_year_id,
    DROP COLUMN IF EXISTS reviewed_by,
    DROP COLUMN IF EXISTS revision_day,
    DROP COLUMN IF EXISTS zanqa_section,
    DROP COLUMN IF EXISTS software_attachment_id,
    DROP COLUMN IF EXISTS setup_steps,
    DROP COLUMN IF EXISTS state,
    DROP COLUMN IF EXISTS account_id;
ALTER TABLE contributions DROP COLUMN IF EXISTS attribution_consent;
""",
        ),
    ]
