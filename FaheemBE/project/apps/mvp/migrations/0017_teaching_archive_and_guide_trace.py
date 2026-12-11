from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0016_reports_and_review")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE educational_materials ADD COLUMN archived_at timestamptz;
WITH ranked AS (
    SELECT m.id,row_number() OVER (PARTITION BY r.file_id ORDER BY
       (SELECT max(o.provider_version) FROM source_metadata_observations o WHERE o.revision_id=r.id) DESC NULLS LAST,
       m.published_at DESC,m.id) AS ordering
    FROM educational_materials m JOIN source_revisions r ON r.id=m.source_revision_id
    WHERE m.withdrawn_at IS NULL
)
UPDATE educational_materials m SET archived_at=now() FROM ranked WHERE ranked.id=m.id AND ranked.ordering>1;
ALTER TABLE guide_requests ADD COLUMN completed_at timestamptz, ADD COLUMN failure_code text,
    ADD COLUMN input_fingerprint char(64), ADD COLUMN elapsed_ms integer, ADD COLUMN contract_version text;
ALTER TABLE recovery_approvers ADD COLUMN qualified_at timestamptz NOT NULL DEFAULT '1970-01-01';
""",
            reverse_sql="""
ALTER TABLE recovery_approvers DROP COLUMN qualified_at;
ALTER TABLE guide_requests DROP COLUMN contract_version, DROP COLUMN elapsed_ms, DROP COLUMN input_fingerprint,
    DROP COLUMN failure_code, DROP COLUMN completed_at;
ALTER TABLE educational_materials DROP COLUMN archived_at;
""",
        ),
    ]
