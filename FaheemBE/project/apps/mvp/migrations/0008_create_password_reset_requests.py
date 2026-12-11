from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0007_add_artifact_and_cleanup_fences')]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE password_reset_requests (
    id uuid PRIMARY KEY, encrypted_phone text,
    requested_at timestamptz NOT NULL DEFAULT now(), settled_at timestamptz
);
CREATE INDEX pending_password_reset_idx ON password_reset_requests (requested_at) WHERE settled_at IS NULL;
""",
            reverse_sql="""
DROP TABLE password_reset_requests
""",
        ),
    ]
