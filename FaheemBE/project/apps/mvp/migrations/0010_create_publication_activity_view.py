from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0009_add_processing_leases')]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE VIEW publication_activity AS
SELECT DISTINCT j.scope_id
FROM processing_jobs j JOIN publication_scopes s ON s.id = j.scope_id AND s.version = j.expected_version
WHERE j.state IN ('queued', 'running', 'waiting_source', 'paused');
""",
            reverse_sql="""
DROP VIEW publication_activity
""",
        ),
    ]
