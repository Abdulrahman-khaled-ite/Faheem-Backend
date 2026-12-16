from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0042_s04_q197_and_identity_origins")]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE OR REPLACE VIEW publication_activity AS
SELECT DISTINCT j.scope_id
FROM processing_jobs j JOIN publication_scopes s ON s.id = j.scope_id AND s.version = j.expected_version
WHERE j.state IN ('queued', 'running', 'waiting_source', 'paused', 'extracting');
""",
            reverse_sql="""
CREATE OR REPLACE VIEW publication_activity AS
SELECT DISTINCT j.scope_id
FROM processing_jobs j JOIN publication_scopes s ON s.id = j.scope_id AND s.version = j.expected_version
WHERE j.state IN ('queued', 'running', 'waiting_source', 'paused');
""",
        ),
    ]
