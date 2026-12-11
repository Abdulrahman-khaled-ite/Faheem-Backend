from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0036_software_link_host")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE drive_file_dispositions DROP CONSTRAINT drive_file_dispositions_reason_check,
    ADD CONSTRAINT drive_file_dispositions_reason_check
    CHECK (reason IN ('UNSUPPORTED_MIME_TYPE','INVALID_PDF','MANAGED_STORAGE_EXCLUDED'));
""",
            # Restoring the old constraint keeps existing exclusion evidence and constrains new writes.
            reverse_sql="""
ALTER TABLE drive_file_dispositions DROP CONSTRAINT drive_file_dispositions_reason_check,
    ADD CONSTRAINT drive_file_dispositions_reason_check
    CHECK (reason IN ('UNSUPPORTED_MIME_TYPE','INVALID_PDF')) NOT VALID;
""",
        ),
    ]
