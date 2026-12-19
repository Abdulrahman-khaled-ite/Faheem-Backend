from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0048_u11_durable_evidence_fields")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE academic_policies
    ADD COLUMN decree_text text;
""",
            reverse_sql="""
ALTER TABLE academic_policies
    DROP COLUMN decree_text;
""",
        ),
    ]
