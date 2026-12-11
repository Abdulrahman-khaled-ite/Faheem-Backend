from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0010_create_publication_activity_view")]
    operations = [
        PostgreSQLSchema(
            sql="""
                CREATE TABLE mvp_rate_limits (
                    bucket char(64) PRIMARY KEY,
                    expires_at timestamptz NOT NULL,
                    hits integer NOT NULL CHECK (hits > 0)
                );
                CREATE INDEX mvp_rate_limits_expiry ON mvp_rate_limits (expires_at);
            """,
            reverse_sql="DROP TABLE mvp_rate_limits",
        ),
    ]
