from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0040_preactivation_claim_candidates")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE managed_copies ADD COLUMN folder_id varchar(128);
""",
            reverse_sql="""
ALTER TABLE managed_copies DROP COLUMN folder_id;
""",
        ),
    ]
