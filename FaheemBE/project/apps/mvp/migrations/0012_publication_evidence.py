from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0011_create_rate_limits")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE parser_profile_scopes (
    profile_id varchar(64) REFERENCES parser_profiles(id),
    scope_id bigint REFERENCES publication_scopes(id),
    profile_digest char(64) NOT NULL,
    evidence_ref text NOT NULL,
    approved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (profile_id, scope_id)
);
CREATE TABLE processing_row_evidence (
    job_id uuid NOT NULL,
    attempt integer NOT NULL,
    evidence_key text NOT NULL,
    row_ref varchar(150),
    academic_record_id bigint REFERENCES academic_records(id),
    disposition text NOT NULL,
    retained_revision_id bigint REFERENCES source_revisions(id),
    PRIMARY KEY (job_id, attempt, evidence_key),
    FOREIGN KEY (job_id, attempt) REFERENCES processing_attempts(job_id, attempt)
);
ALTER TABLE publication_scopes ADD COLUMN accepted_observation_id bigint REFERENCES source_metadata_observations(id);
UPDATE publication_scopes s SET accepted_observation_id=j.observation_id
FROM publication_versions p JOIN processing_jobs j ON j.id=p.job_id
WHERE p.scope_id=s.id AND p.version=s.version;
""",
            reverse_sql="""
ALTER TABLE publication_scopes DROP COLUMN accepted_observation_id;
DROP TABLE processing_row_evidence, parser_profile_scopes;
""",
        ),
    ]
