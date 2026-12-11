from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0003_create_identity_and_telegram')]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE academic_policies (
    id uuid PRIMARY KEY, version text NOT NULL UNIQUE,
    first_year smallint NOT NULL, last_year smallint NOT NULL CHECK (last_year >= first_year),
    rules jsonb NOT NULL, authority_ref text NOT NULL, activation_actor bigint,
    activated_at timestamptz,
    EXCLUDE USING gist (int4range(first_year, last_year, '[]') WITH &&) WHERE (activated_at IS NOT NULL)
);
CREATE FUNCTION prevent_active_policy_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.activated_at IS NOT NULL THEN
        RAISE EXCEPTION 'Active academic policy is immutable';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_academic_policy BEFORE UPDATE OR DELETE ON academic_policies
    FOR EACH ROW EXECUTE FUNCTION prevent_active_policy_change();
CREATE TABLE year_end_inputs (
    academic_record_id bigint REFERENCES academic_records(id),
    academic_year_id bigint REFERENCES academic_years(id),
    study_year_id smallint NOT NULL REFERENCES study_years(id),
    completeness_ref text NOT NULL, confirmed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (academic_record_id, academic_year_id)
);
""",
            reverse_sql="""
DROP TABLE year_end_inputs, academic_policies; DROP FUNCTION prevent_active_policy_change()
""",
        ),
    ]
