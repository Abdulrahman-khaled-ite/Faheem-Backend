from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0015_academic_period_evaluation")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE student_reports (
    id uuid PRIMARY KEY,
    account_id bigint NOT NULL REFERENCES student_accounts(id),
    scope_id bigint REFERENCES publication_scopes(id),
    target_chat bigint NOT NULL,
    state text NOT NULL CHECK (state IN ('queued','rendering','sending','sent','failed','unknown')),
    attempts integer NOT NULL DEFAULT 0,
    requested_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX queued_student_reports ON student_reports(requested_at) WHERE state='queued';
CREATE INDEX student_report_history ON student_reports(account_id,requested_at);
CREATE TABLE material_reports (
    id uuid PRIMARY KEY,
    account_id bigint NOT NULL REFERENCES student_accounts(id),
    material_id uuid NOT NULL REFERENCES educational_materials(id),
    reason text NOT NULL CHECK (reason IN ('rights','incorrect','privacy','other')),
    state text NOT NULL DEFAULT 'submitted' CHECK (state IN ('submitted','resolved','dismissed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    reviewed_at timestamptz
);
CREATE UNIQUE INDEX pending_material_report ON material_reports(account_id,material_id) WHERE state='submitted';
ALTER TABLE processing_row_evidence ADD COLUMN reviewed_at timestamptz, ADD COLUMN reviewed_by bigint REFERENCES telegram_admins(telegram_id),
    ADD COLUMN review_ref text, ADD COLUMN resolution text;
ALTER TABLE yearly_exam_identities ADD COLUMN roster_name_key text;
UPDATE yearly_exam_identities i SET roster_name_key=r.normalized_name FROM academic_records r WHERE r.id=i.academic_record_id;
""",
            reverse_sql="""
ALTER TABLE processing_row_evidence DROP COLUMN resolution, DROP COLUMN review_ref, DROP COLUMN reviewed_by, DROP COLUMN reviewed_at;
ALTER TABLE yearly_exam_identities DROP COLUMN roster_name_key;
DROP TABLE material_reports, student_reports;
""",
        ),
    ]
