from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0032_password_reset_deliveries")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE outbox_events ADD COLUMN evaluation_offset integer NOT NULL DEFAULT 0 CHECK (evaluation_offset >= 0);
""",
            reverse_sql="ALTER TABLE outbox_events DROP COLUMN evaluation_offset;",
        ),
    ]
