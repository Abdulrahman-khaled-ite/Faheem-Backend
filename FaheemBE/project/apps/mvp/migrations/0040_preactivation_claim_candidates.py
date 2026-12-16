from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0039_telegram_callbacks")]

    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE claim_candidates
    ALTER COLUMN account_id DROP NOT NULL,
    ADD COLUMN challenge_digest char(64) REFERENCES identity_challenges(digest) ON DELETE CASCADE,
    ADD CONSTRAINT claim_candidate_owner CHECK (account_id IS NOT NULL OR challenge_digest IS NOT NULL);
CREATE INDEX claim_candidate_challenge ON claim_candidates (challenge_digest)
    WHERE challenge_digest IS NOT NULL AND consumed_at IS NULL;
""",
            reverse_sql="""
DELETE FROM claim_candidates WHERE account_id IS NULL;
DROP INDEX claim_candidate_challenge;
ALTER TABLE claim_candidates
    DROP CONSTRAINT claim_candidate_owner,
    DROP COLUMN challenge_digest,
    ALTER COLUMN account_id SET NOT NULL;
""",
        ),
    ]
