from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0028_drive_poll_reconciliation")]
    operations = [
        PostgreSQLSchema(
            sql="ALTER TABLE processing_attempts ADD COLUMN layout_id varchar(40);",
            reverse_sql="ALTER TABLE processing_attempts DROP COLUMN layout_id;",
        ),
    ]
