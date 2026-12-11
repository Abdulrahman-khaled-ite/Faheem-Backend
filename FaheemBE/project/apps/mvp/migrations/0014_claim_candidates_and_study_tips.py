from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0013_drive_reconciliation")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE INDEX official_record_name_prefix ON academic_records (normalized_name text_pattern_ops)
    WHERE provenance='faculty' AND replaced_by IS NULL;
CREATE TABLE claim_candidates (
    digest char(64) PRIMARY KEY,
    account_id bigint NOT NULL REFERENCES student_accounts(id),
    record_id bigint NOT NULL REFERENCES academic_records(id),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz
);
CREATE INDEX claim_candidate_expiry ON claim_candidates(expires_at);
CREATE TABLE study_tips (
    id uuid PRIMARY KEY,
    account_id bigint NOT NULL REFERENCES student_accounts(id),
    course_id bigint NOT NULL REFERENCES courses(id),
    academic_year_id bigint NOT NULL REFERENCES academic_years(id),
    title varchar(150) NOT NULL,
    body varchar(2000) NOT NULL,
    rights_ref text NOT NULL,
    state text NOT NULL DEFAULT 'draft'
        CHECK (state IN ('draft','submitted','rejected','published','withdrawn')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    reviewed_by bigint REFERENCES telegram_admins(telegram_id),
    review_ref text,
    published_at timestamptz,
    withdrawn_at timestamptz,
    FOREIGN KEY (course_id,academic_year_id) REFERENCES course_offerings(course_id,academic_year_id),
    CHECK ((state='published' AND published_at IS NOT NULL AND withdrawn_at IS NULL)
        OR (state='withdrawn' AND published_at IS NOT NULL AND withdrawn_at IS NOT NULL)
        OR (state IN ('draft','submitted','rejected') AND published_at IS NULL AND withdrawn_at IS NULL))
);
CREATE INDEX published_study_tips ON study_tips(course_id,academic_year_id,published_at) WHERE state='published';
""",
            reverse_sql="DROP TABLE study_tips, claim_candidates; DROP INDEX official_record_name_prefix;",
        ),
    ]
