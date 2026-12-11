from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0022_content_metadata")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE identity_challenges ADD COLUMN telegram_id bigint CHECK (telegram_id>0),
    ADD COLUMN encrypted_nonce text, ADD COLUMN verified_evidence varchar(150),
    ADD CHECK (telegram_id IS NULL OR kind='phone');
CREATE UNIQUE INDEX active_telegram_onboarding ON identity_challenges (telegram_id)
    WHERE telegram_id IS NOT NULL AND consumed_at IS NULL;
""",
            reverse_sql="""
DELETE FROM identity_challenges WHERE telegram_id IS NOT NULL;
DROP INDEX active_telegram_onboarding;
ALTER TABLE identity_challenges DROP COLUMN verified_evidence, DROP COLUMN encrypted_nonce, DROP COLUMN telegram_id;
""",
        ),
    ]
