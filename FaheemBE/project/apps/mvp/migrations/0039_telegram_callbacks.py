from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0038_reconcile_curriculum_evaluations")]

    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE telegram_callbacks (
    digest char(64) PRIMARY KEY,
    telegram_id bigint NOT NULL CHECK (telegram_id > 0),
    encrypted_command text NOT NULL,
    one_time boolean NOT NULL DEFAULT true,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz
);
CREATE INDEX telegram_callback_expiry ON telegram_callbacks (expires_at);
""",
            reverse_sql="DROP TABLE telegram_callbacks;",
        ),
    ]
