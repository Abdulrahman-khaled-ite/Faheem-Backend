from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0047_u06_lost_chat_recovery")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE processing_row_evidence
    ADD COLUMN reason_code text,
    ADD COLUMN retained_row_ref varchar(150),
    ADD COLUMN retained_publication_version bigint;
""",
            reverse_sql="""
ALTER TABLE processing_row_evidence
    DROP COLUMN retained_publication_version,
    DROP COLUMN retained_row_ref,
    DROP COLUMN reason_code;
""",
        ),
    ]
