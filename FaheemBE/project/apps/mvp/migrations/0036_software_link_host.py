from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0035_managed_material_download_check")]
    operations = [
        PostgreSQLSchema(
            sql=r"""
CREATE FUNCTION software_link_host(link text) RETURNS text
LANGUAGE SQL IMMUTABLE STRICT PARALLEL SAFE AS $host$
    WITH parsed AS (
        SELECT substring(link FROM '(?i)^https://(\[[0-9a-f:.]+\]|[[:alnum:]](?:[[:alnum:]-]*[[:alnum:]])?(?:\.[[:alnum:]](?:[[:alnum:]-]*[[:alnum:]])?)*\.?)(?:[/?#]|$)') AS authority
        WHERE link !~ '[[:space:][:cntrl:]]' AND strpos(link,chr(92))=0
    )
    SELECT CASE WHEN left(authority,1)='[' THEN
        CASE WHEN pg_input_is_valid(btrim(authority,'[]'),'inet') THEN
            CASE WHEN family(btrim(authority,'[]')::inet)=6 THEN lower(btrim(authority,'[]')) END
        END
        ELSE lower(authority)
    END FROM parsed;
$host$;
""",
            reverse_sql="DROP FUNCTION software_link_host(text);",
        ),
    ]
