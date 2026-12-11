from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0021_outbox_recovery")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE contributions ADD COLUMN academic_year_id bigint,
    ADD COLUMN category text NOT NULL DEFAULT 'summary' CHECK (category IN ('summary','reference')),
    ADD FOREIGN KEY (course_id,academic_year_id) REFERENCES course_offerings(course_id,academic_year_id);
ALTER TABLE course_resources ADD COLUMN software_platform varchar(100), ADD COLUMN software_version varchar(100),
    ADD COLUMN software_requirements varchar(500);
""",
            reverse_sql="""
ALTER TABLE course_resources DROP COLUMN software_requirements, DROP COLUMN software_version, DROP COLUMN software_platform;
ALTER TABLE contributions DROP COLUMN category, DROP COLUMN academic_year_id;
""",
        ),
    ]
