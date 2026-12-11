from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0030_assessment_enrollment_snapshots")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE identity_challenges ADD COLUMN proof_attempts smallint NOT NULL DEFAULT 0 CHECK (proof_attempts >= 0);
""",
            reverse_sql="ALTER TABLE identity_challenges DROP COLUMN proof_attempts;",
        ),
    ]
