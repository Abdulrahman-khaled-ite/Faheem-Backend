from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0046_u05_claim_review_and_disclosure')]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE identity_challenges DROP CONSTRAINT IF EXISTS identity_challenges_kind_check;
ALTER TABLE identity_challenges
    ADD CONSTRAINT identity_challenges_kind_check
    CHECK (kind IN ('phone', 'bind', 'reset', 'lost_chat'));
""",
            reverse_sql="""
DELETE FROM identity_challenges WHERE kind = 'lost_chat';
ALTER TABLE identity_challenges DROP CONSTRAINT IF EXISTS identity_challenges_kind_check;
ALTER TABLE identity_challenges
    ADD CONSTRAINT identity_challenges_kind_check
    CHECK (kind IN ('phone', 'bind', 'reset'));
""",
        ),
    ]
