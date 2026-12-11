from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0018_faculty_teaching_queue")]
    operations = [
        PostgreSQLSchema(
            sql="""
ALTER TABLE guide_requests ADD COLUMN plan jsonb, ADD COLUMN generation_approval text,
    ADD COLUMN dispatch_token uuid, ADD COLUMN dispatched_at timestamptz;
CREATE INDEX guide_queue_idx ON guide_requests (requested_at,id) WHERE state='queued';
UPDATE derived_academic_states SET result=result-'effective_courses' WHERE computed_revision IS DISTINCT FROM input_revision;
UPDATE annual_academic_evaluations e SET result=e.result-'effective_courses'
FROM derived_academic_states d WHERE d.academic_record_id=e.academic_record_id AND d.input_revision<>e.input_revision;
""",
            reverse_sql="""
UPDATE guide_requests SET state='source_only',result=NULL WHERE generation_approval IS NOT NULL AND state='ready';
DROP INDEX guide_queue_idx;
ALTER TABLE guide_requests DROP COLUMN dispatched_at, DROP COLUMN dispatch_token,
    DROP COLUMN generation_approval, DROP COLUMN plan;
""",
        ),
    ]
