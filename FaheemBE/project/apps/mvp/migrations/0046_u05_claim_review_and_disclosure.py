from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0045_s10_contributions_tips_and_resources')]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE claim_candidates
    ADD COLUMN IF NOT EXISTS match_basis text NOT NULL DEFAULT 'name',
    ADD COLUMN IF NOT EXISTS match_count integer NOT NULL DEFAULT 1;

ALTER TABLE record_claims
    ADD COLUMN IF NOT EXISTS match_basis text NOT NULL DEFAULT 'invitation',
    ADD COLUMN IF NOT EXISTS match_count integer NOT NULL DEFAULT 1;
""",
            reverse_sql="""
ALTER TABLE record_claims
    DROP COLUMN IF EXISTS match_count,
    DROP COLUMN IF EXISTS match_basis;

ALTER TABLE claim_candidates
    DROP COLUMN IF EXISTS match_count,
    DROP COLUMN IF EXISTS match_basis;
""",
        ),
    ]
