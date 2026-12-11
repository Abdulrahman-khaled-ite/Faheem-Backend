from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0005_create_educational_content')]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE record_claim_invitations (
    digest char(64) PRIMARY KEY, account_id bigint NOT NULL REFERENCES student_accounts(id),
    record_id bigint NOT NULL REFERENCES academic_records(id), evidence_ref text NOT NULL,
    issued_by bigint NOT NULL, expires_at timestamptz NOT NULL, consumed_at timestamptz
);
""",
            reverse_sql="""
DROP TABLE record_claim_invitations
""",
        ),
    ]
