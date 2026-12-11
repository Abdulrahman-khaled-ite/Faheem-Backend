from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0031_phone_proof_attempts")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE password_reset_requests ADD COLUMN requested_telegram_id bigint;
CREATE TABLE password_reset_deliveries (
    request_id uuid PRIMARY KEY REFERENCES password_reset_requests(id) ON DELETE CASCADE,
    account_id bigint NOT NULL REFERENCES student_accounts(id),
    telegram_id bigint NOT NULL CHECK (telegram_id > 0),
    challenge_digest char(64) NOT NULL,
    state text NOT NULL CHECK (state IN ('sending','sent','failed','unknown')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX reset_delivery_account_idx ON password_reset_deliveries (account_id,created_at DESC,request_id DESC);
CREATE INDEX reset_delivery_interrupted_idx ON password_reset_deliveries (updated_at) WHERE state='sending';
""",
            reverse_sql="""
DROP TABLE password_reset_deliveries;
ALTER TABLE password_reset_requests DROP COLUMN requested_telegram_id;
""",
        ),
    ]
