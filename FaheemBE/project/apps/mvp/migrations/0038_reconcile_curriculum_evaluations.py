from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [("mvp", "0037_managed_storage_exclusion")]

    operations = [
        PostgreSQLSchema(
            sql="""
LOCK TABLE curriculum_courses IN SHARE ROW EXCLUSIVE MODE;
WITH affected AS (
    SELECT d.academic_record_id FROM derived_academic_states d
    JOIN academic_records r ON r.id=d.academic_record_id
    WHERE r.provenance='faculty' AND r.replaced_by IS NULL
      AND EXISTS (SELECT 1 FROM curriculum_courses c WHERE c.department_code=r.department_code)
    ORDER BY d.academic_record_id FOR UPDATE OF d
), invalidated AS (
    UPDATE derived_academic_states d SET input_revision=d.input_revision+1,
        invalidated_at=CASE WHEN d.computed_revision=d.input_revision THEN now() ELSE d.invalidated_at END,
        result=d.result-'effective_courses'
    FROM affected a WHERE d.academic_record_id=a.academic_record_id RETURNING d.academic_record_id
), cleared AS (
    UPDATE annual_academic_evaluations e SET result=e.result-'effective_courses'
    FROM invalidated d WHERE e.academic_record_id=d.academic_record_id AND e.result ? 'effective_courses'
), numbered AS (
    SELECT academic_record_id,(row_number() OVER (ORDER BY academic_record_id)-1)/100 AS batch FROM invalidated
), events AS (
    SELECT gen_random_uuid() AS id,jsonb_agg(academic_record_id ORDER BY academic_record_id) AS record_ids
    FROM numbered GROUP BY batch
)
INSERT INTO outbox_events (id,type,effect_key,payload,available_at)
SELECT id,'AcademicCurriculumUpdated','curriculum-upgrade:' || id,jsonb_build_object('record_ids',record_ids),now()
FROM events;
""",
            # The queued recomputation only updates projections. Reversing preserves its audit evidence.
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
