from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0025_guide_assessment_scope")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE contributions ADD COLUMN scanner_state text
    CHECK (scanner_state IN ('clean','rejected','unavailable','unverified')),
    ADD COLUMN scanned_at timestamptz, ADD COLUMN scanner_digest char(64);
CREATE INDEX contribution_account_history ON contributions(account_id,created_at DESC,id);
""",
            reverse_sql="""
DROP INDEX contribution_account_history;
ALTER TABLE contributions DROP COLUMN scanner_state,DROP COLUMN scanned_at,DROP COLUMN scanner_digest;
""",
        ),
    ]
