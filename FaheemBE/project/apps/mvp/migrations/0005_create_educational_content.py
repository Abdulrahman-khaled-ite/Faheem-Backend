from django.db import migrations

from apps.mvp.migration_operations import PostgreSQLSchema


class Migration(migrations.Migration):
    dependencies = [('mvp', '0004_create_academic_policies')]
    operations = [
        PostgreSQLSchema(
            sql="""
CREATE TABLE teaching_roots (
    root_id varchar(128) PRIMARY KEY REFERENCES faculty_roots(id),
    course_id bigint NOT NULL REFERENCES courses(id),
    category text NOT NULL CHECK (category IN ('lecture', 'slides', 'exercise', 'reference')),
    rights_ref text NOT NULL
);
CREATE TABLE educational_materials (
    id uuid PRIMARY KEY, course_id bigint NOT NULL REFERENCES courses(id),
    academic_year_id bigint REFERENCES academic_years(id),
    source_revision_id bigint UNIQUE REFERENCES source_revisions(id),
    provider_id varchar(128) NOT NULL UNIQUE,
    source_class text NOT NULL CHECK (source_class IN ('faculty', 'contribution')),
    category text NOT NULL CHECK (category IN ('lecture', 'slides', 'exercise', 'reference', 'summary')),
    title text NOT NULL, search_title text NOT NULL, rights_ref text NOT NULL, attribution text NOT NULL,
    digest char(64) NOT NULL, byte_size integer NOT NULL CHECK (byte_size > 0),
    excerpt text, ai_approved_at timestamptz,
    published_at timestamptz NOT NULL DEFAULT now(), withdrawn_at timestamptz
);
CREATE INDEX material_course_idx ON educational_materials(course_id, academic_year_id, title) WHERE withdrawn_at IS NULL;
CREATE TABLE contributions (
    id uuid PRIMARY KEY, account_id bigint NOT NULL REFERENCES student_accounts(id),
    course_id bigint NOT NULL REFERENCES courses(id), title text NOT NULL,
    rights_ref text NOT NULL, telegram_file_id text NOT NULL,
    state text NOT NULL DEFAULT 'submitted' CHECK (state IN ('submitted', 'approved', 'rejected', 'published', 'withdrawn')),
    reviewed_by bigint, review_ref text, material_id uuid REFERENCES educational_materials(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE course_resources (
    id uuid PRIMARY KEY, course_id bigint NOT NULL REFERENCES courses(id),
    kind text NOT NULL CHECK (kind IN ('zanqa', 'software')),
    title text NOT NULL, description text NOT NULL, url text,
    material_id uuid REFERENCES educational_materials(id),
    approval_ref text, approved_by bigint, approved_at timestamptz, withdrawn_at timestamptz,
    CHECK ((kind = 'zanqa' AND material_id IS NOT NULL AND url IS NULL)
        OR (kind = 'software' AND url IS NOT NULL AND material_id IS NULL))
);
CREATE TABLE guide_requests (
    id uuid PRIMARY KEY, account_id bigint NOT NULL REFERENCES student_accounts(id),
    course_id bigint NOT NULL REFERENCES courses(id), topic text NOT NULL,
    source_ids jsonb NOT NULL, state text NOT NULL DEFAULT 'queued',
    result jsonb, model_version text, requested_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX guide_quota_idx ON guide_requests(account_id, requested_at);
""",
            reverse_sql="""
DROP TABLE guide_requests, course_resources, contributions, educational_materials, teaching_roots
""",
        ),
    ]
