from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0033_outbox_evaluation_progress")]
    operations = [
        PostgreSQLSchema(
            sql="CREATE INDEX assessment_enrollments_record_idx ON assessment_enrollments(academic_record_id,scope_id);",
            reverse_sql="DROP INDEX assessment_enrollments_record_idx;",
        ),
    ]
