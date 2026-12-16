from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0041_managed_copy_folder_id")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE processing_attempts
    ADD COLUMN correlation_id text,
    ADD COLUMN remote_accepted_at timestamptz,
    ADD COLUMN remote_artifact_ref text,
    ADD COLUMN remote_artifact_digest char(64);
ALTER TABLE yearly_exam_identities
    ADD COLUMN evidence_origin char(64);
CREATE TABLE official_identity_intents (
    observation_id bigint NOT NULL REFERENCES source_metadata_observations(id),
    row_ref varchar(150) NOT NULL,
    exam_number varchar(32) NOT NULL CHECK (exam_number ~ '^[0-9]+$'),
    university_id varchar(64) NOT NULL,
    official_name text NOT NULL,
    department_code varchar(32) REFERENCES departments(code),
    evidence_ref text NOT NULL CHECK (length(trim(evidence_ref)) > 0),
    evidence_origin char(64) NOT NULL CHECK (evidence_origin ~ '^[0-9a-f]{64}$'),
    approved_by bigint NOT NULL REFERENCES telegram_admins(telegram_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    consumed_at timestamptz,
    academic_record_id bigint REFERENCES academic_records(id),
    PRIMARY KEY (observation_id, row_ref)
);
""",
            reverse_sql="""
DROP TABLE official_identity_intents;
ALTER TABLE yearly_exam_identities DROP COLUMN evidence_origin;
ALTER TABLE processing_attempts
    DROP COLUMN remote_artifact_digest,
    DROP COLUMN remote_artifact_ref,
    DROP COLUMN remote_accepted_at,
    DROP COLUMN correlation_id;
""",
        ),
    ]
