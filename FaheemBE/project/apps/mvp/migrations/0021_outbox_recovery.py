from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0020_contribution_review")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE outbox_events ADD COLUMN failure_count integer NOT NULL DEFAULT 0,
    ADD COLUMN failure_code text, ADD COLUMN blocked_at timestamptz;
""",
            reverse_sql="ALTER TABLE outbox_events DROP COLUMN blocked_at, DROP COLUMN failure_code, DROP COLUMN failure_count;",
        ),
    ]
