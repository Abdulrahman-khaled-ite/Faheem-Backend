from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0019_guide_generation")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE contributions ADD COLUMN preview_digest char(64), ADD COLUMN previewed_by bigint,
    ADD COLUMN previewed_at timestamptz;
""",
            reverse_sql="ALTER TABLE contributions DROP COLUMN previewed_at, DROP COLUMN previewed_by, DROP COLUMN preview_digest;",
        ),
    ]
