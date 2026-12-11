from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0034_assessment_enrollments_record_index")]
    operations = [
        PostgreSQLSchema(
            sql="ALTER TABLE managed_copy_checks ADD COLUMN download_check_requested_at timestamptz;",
            reverse_sql="ALTER TABLE managed_copy_checks DROP COLUMN download_check_requested_at;",
        ),
    ]
