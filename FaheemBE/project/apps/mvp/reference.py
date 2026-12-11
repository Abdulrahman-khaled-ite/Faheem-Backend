from django.db import transaction
from django.utils.timezone import now
from rest_framework import serializers as s

from .academic import validated
from .identity import EVIDENCE, audit
from .publication import emit, invalidate, invalidate_records
from .support import arabic_key, config, digest, encoded, execute, insert, one, query, require


class Session(s.Serializer):
    order = s.IntegerField(min_value=1, max_value=100)
    name = s.CharField(max_length=150)


class CalendarYear(s.Serializer):
    start_year = s.IntegerField(min_value=1900, max_value=2200)
    sessions = Session(many=True, min_length=1, max_length=10)


class Department(s.Serializer):
    code = s.CharField(max_length=32)
    name = s.CharField(max_length=150)


class Offering(s.Serializer):
    year = s.IntegerField(min_value=1900, max_value=2200)
    sessions = s.ListField(child=s.IntegerField(min_value=1, max_value=100), min_length=1)


class Course(s.Serializer):
    code = s.CharField(max_length=64)
    name = s.CharField(max_length=150)
    study_year = s.IntegerField(min_value=1, max_value=5)
    semester = s.IntegerField(min_value=1, max_value=2)
    departments = s.ListField(child=s.CharField(max_length=32), min_length=1)
    offerings = Offering(many=True)
    aliases = s.ListField(child=s.CharField(max_length=150), max_length=30)


class Catalogue(s.Serializer):
    authority_ref = s.CharField(max_length=150)
    calendar = CalendarYear(many=True, min_length=1)
    departments = Department(many=True, min_length=1)
    courses = Course(many=True, min_length=1, max_length=1000)


def _distinct(rows, key):
    return len(rows) == len({row[key] for row in rows})


def _schedule_evaluation(records, event_type, effect_key):
    ordered = sorted(records)
    invalidate_records(ordered)
    for index in range(0, len(ordered), 100):
        emit(event_type, f"{effect_key}:{index // 100}", {"record_ids": ordered[index:index + 100]})


@transaction.atomic
def import_catalogue(payload, fingerprint):
    data = validated(Catalogue, payload)
    require(_distinct(data["calendar"], "start_year") and _distinct(data["courses"], "code")
            and _distinct(data["departments"], "code"), 422)
    execute("LOCK TABLE faheem_mvp.courses IN SHARE ROW EXCLUSIVE MODE")
    for department in data["departments"]:
        execute("""
            INSERT INTO faheem_mvp.departments (code,name) VALUES (%s,%s)
            ON CONFLICT (code) DO UPDATE SET name=excluded.name
        """, (department["code"], department["name"]))
    years, sessions = {}, {}
    for year in data["calendar"]:
        start = year["start_year"]
        insert("academic_years", {"start_year": start, "label": f"{start}-{start + 1}"}, ignore=True)
        years[start] = one("SELECT id FROM faheem_mvp.academic_years WHERE start_year=%s", (start,))["id"]
        require(_distinct(year["sessions"], "order"), 422, "SESSION_MAPPING_CONFLICT")
        for session in year["sessions"]:
            order = session["order"]
            stored = one("SELECT id,label FROM faheem_mvp.exam_sessions WHERE academic_year_id=%s AND official_order=%s",
                         (years[start], order))
            require(not stored or stored["label"] == session["name"], 422, "SESSION_MAPPING_CONFLICT")
            sessions[start, order] = stored["id"] if stored else insert("exam_sessions", {
                "academic_year_id": years[start], "official_order": order, "label": session["name"],
            }, returning="id")
    slots = 0
    changed_departments = set()
    for course in data["courses"]:
        stored = one("SELECT id,original_study_year_id FROM faheem_mvp.courses WHERE code=%s", (course["code"],))
        require(not stored or stored["original_study_year_id"] == course["study_year"], 422, "ORIGINAL_STUDY_YEAR_CHANGED")
        course_id = stored["id"] if stored else insert("courses", {
            "code": course["code"], "name": course["name"], "original_study_year_id": course["study_year"],
        }, returning="id")
        for alias in {arabic_key(name) for name in [course["name"], *course["aliases"]]}:
            insert("course_aliases", {"course_id": course_id, "normalized_alias": alias}, ignore=True)
        for department in course["departments"]:
            previous = one("SELECT semester FROM faheem_mvp.curriculum_courses WHERE course_id=%s AND department_code=%s",
                           (course_id, department))
            require(not previous or previous["semester"] == course["semester"], 422, "CURRICULUM_SEMESTER_CONFLICT")
            added = insert("curriculum_courses", {"course_id": course_id, "department_code": department,
                "semester": course["semester"], "evidence_ref": data["authority_ref"]}, ignore=True)
            if added:
                changed_departments.add(department)
        for offering in course["offerings"]:
            year = offering["year"]
            require(year in years, 422, "OFFERING_YEAR_UNAPPROVED")
            keys = {"course_id": course_id, "academic_year_id": years[year]}
            insert("course_offerings", keys, ignore=True)
            for order in offering["sessions"]:
                require((year, order) in sessions, 422, "OFFERING_SESSION_UNAPPROVED")
                slot = {**keys, "exam_session_id": sessions[year, order]}
                insert("assessment_slots", slot, ignore=True)
                slots += insert("publication_scopes", slot, ignore=True)
    if changed_departments:
        records = [row["id"] for row in query("""
            SELECT r.id FROM faheem_mvp.academic_records r
            JOIN faheem_mvp.derived_academic_states d ON d.academic_record_id=r.id
            WHERE r.department_code=ANY(%s::varchar[]) AND r.provenance='faculty' AND r.replaced_by IS NULL
        """, (sorted(changed_departments),))]
        _schedule_evaluation(records, "AcademicCurriculumUpdated", f"curriculum:{fingerprint}")
    audit("reference_catalogue_reconciled", None, fingerprint, data["authority_ref"])
    return {"courses": len(data["courses"]), "calendar_years": len(years), "scopes_added": slots}


class Student(s.Serializer):
    university_id = s.CharField(max_length=64)
    exam_number = s.RegexField(r"\A[0-9]{1,32}\Z", trim_whitespace=False)
    official_name = s.CharField(max_length=250)
    department_code = s.CharField(max_length=32, required=False, allow_null=True)


class Roster(s.Serializer):
    start_year = s.IntegerField(min_value=1900, max_value=2200)
    source_ref = s.CharField(max_length=150)
    students = Student(many=True, min_length=1, max_length=20_000)


class Enrollment(s.Serializer):
    scope_id = s.IntegerField(min_value=1, max_value=2**63 - 1)
    snapshot_version = s.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    exam_numbers = s.ListField(child=s.RegexField(r"\A[0-9]{1,32}\Z", trim_whitespace=False),
                               max_length=20_000)


class EnrollmentDocument(s.Serializer):
    source_ref = s.CharField(max_length=150)
    assessments = Enrollment(many=True, min_length=1, max_length=200)


def _reconcile_enrollment(item, evidence):
    scope_id, exam_numbers = item["scope_id"], item["exam_numbers"]
    version = item.get("snapshot_version")
    scope = one("SELECT academic_year_id FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (scope_id,))
    require(scope and len(set(exam_numbers)) == len(exam_numbers), 422)
    latest = one("""
        SELECT version FROM faheem_mvp.assessment_enrollment_snapshots WHERE scope_id=%s ORDER BY version DESC LIMIT 1
    """, (scope_id,))
    if version is None:
        require(exam_numbers, 422, "ENROLLMENT_SCOPE_EMPTY")
        require(not latest, 409, "ENROLLMENT_SNAPSHOT_REQUIRED")
    else:
        require(EVIDENCE.fullmatch(evidence), 422, "ENROLLMENT_SNAPSHOT_EVIDENCE_REQUIRED")
        fingerprint = digest(encoded([evidence, sorted(exam_numbers)]))
        if latest and version <= latest["version"]:
            previous = one("""
                SELECT snapshot_digest FROM faheem_mvp.assessment_enrollment_snapshots WHERE scope_id=%s AND version=%s
            """, (scope_id, version))
            require(previous and previous["snapshot_digest"] == fingerprint, 409, "ENROLLMENT_SNAPSHOT_CONFLICT")
            return set()
        require(version == (latest["version"] + 1 if latest else 1), 409, "ENROLLMENT_SNAPSHOT_VERSION_GAP")

    records = query("""
        SELECT i.academic_record_id FROM faheem_mvp.yearly_exam_identities i
        JOIN faheem_mvp.academic_records r ON r.id=i.academic_record_id
        WHERE i.academic_year_id=%s AND i.exam_number=ANY(%s::text[]) AND r.provenance='faculty' AND r.replaced_by IS NULL
    """, (scope["academic_year_id"], exam_numbers))
    require(len(records) == len(exam_numbers), 422, "ENROLLMENT_IDENTITY_UNVERIFIED")
    record_ids = [row["academic_record_id"] for row in records]
    added = query("""
        INSERT INTO faheem_mvp.assessment_enrollments (scope_id,academic_record_id,evidence_ref)
        SELECT %s,record_id,%s FROM unnest(%s::bigint[]) AS enrolled(record_id)
        ON CONFLICT DO NOTHING RETURNING academic_record_id
    """, (scope_id, evidence, record_ids))
    changed = {row["academic_record_id"] for row in added}
    if version is not None:
        removed = query("""
            DELETE FROM faheem_mvp.assessment_enrollments WHERE scope_id=%s AND NOT (academic_record_id=ANY(%s::bigint[]))
            RETURNING academic_record_id
        """, (scope_id, record_ids))
        changed.update(row["academic_record_id"] for row in removed)
        insert("assessment_enrollment_snapshots", {"scope_id": scope_id, "version": version,
               "snapshot_digest": fingerprint, "evidence_ref": evidence, "student_count": len(record_ids)})
        audit("assessment_enrollment_snapshot_accepted", None, f"{scope_id}:{version}", evidence)
    return changed


@transaction.atomic
def import_enrollments(payload, fingerprint):
    data = validated(EnrollmentDocument, payload)
    require(_distinct(data["assessments"], "scope_id"), 422)
    changed = set()
    for item in sorted(data["assessments"], key=lambda entry: entry["scope_id"]):
        changed.update(_reconcile_enrollment(item, data["source_ref"]))
    _schedule_evaluation(changed, "AssessmentEnrollmentUpdated", f"enrollment:{fingerprint}")
    audit("assessment_enrollment_imported", None, fingerprint, data["source_ref"])
    return len(changed)


@transaction.atomic
def import_roster(payload, fingerprint):
    data = validated(Roster, payload)
    year = one("SELECT id FROM faheem_mvp.academic_years WHERE start_year=%s FOR UPDATE", (data["start_year"],))
    require(year and _distinct(data["students"], "university_id") and _distinct(data["students"], "exam_number"), 422)
    requested = {student["department_code"] for student in data["students"] if student.get("department_code") is not None}
    departments = {row["code"] for row in query("""
        SELECT code FROM faheem_mvp.departments WHERE code=ANY(%s::varchar[])
    """, (sorted(requested),))} if requested else set()
    total = 0
    assigned = set()
    for student in data["students"]:
        name = arabic_key(student["official_name"])
        record = one("SELECT * FROM faheem_mvp.academic_records WHERE university_id=%s FOR UPDATE", (student["university_id"],))
        require(not record or (record["normalized_name"] == name and record["provenance"] == "faculty"
                               and record["replaced_by"] is None), 422, "ROSTER_IDENTITY_REVIEW_REQUIRED")
        department = student.get("department_code")
        if department is not None and (not record or record["department_code"] is None):
            require(department in departments, 422, "ROSTER_DEPARTMENT_UNKNOWN")
        record_id = record["id"] if record else insert("academic_records", {
            "university_id": student["university_id"], "official_name": student["official_name"],
            "department_code": department, "normalized_name": name, "provenance": "faculty",
        }, returning="id")
        if record and record["department_code"] is None and department is not None:
            execute("UPDATE faheem_mvp.academic_records SET department_code=%s WHERE id=%s", (department, record_id))
            assigned.add(record_id)
            audit("faculty_department_assigned", None, record_id, data["source_ref"])
        key = (year["id"], student["exam_number"])
        require(not one("""
            SELECT 1 FROM faheem_mvp.retired_yearly_exam_identities WHERE academic_year_id=%s AND exam_number=%s
        """, key), 409, "RETIRED_ANNUAL_NUMBER_REQUIRES_REVIEW")
        identity = one("SELECT academic_record_id FROM faheem_mvp.yearly_exam_identities WHERE academic_year_id=%s AND exam_number=%s", key)
        if identity:
            require(identity["academic_record_id"] == record_id, 422, "ANNUAL_NUMBER_CONFLICT")
            continue
        added = insert("yearly_exam_identities", {
            "academic_year_id": key[0], "exam_number": key[1], "academic_record_id": record_id,
            "evidence_ref": data["source_ref"], "verified_at": now(), "roster_name_key": name,
        }, ignore=True)
        require(added, 422, "ROSTER_RECORD_ANNUAL_NUMBER_CONFLICT")
        total += added
    _schedule_evaluation(assigned, "AcademicDepartmentAssigned", f"roster-department:{fingerprint}")
    audit("yearly_faculty_roster_imported", None, fingerprint, data["source_ref"])
    return total


@transaction.atomic
def confirm_year_end(record, year, study_year, actor, evidence):
    require(config("policy_activation") and 1 <= study_year <= 5, 503)
    require(one("""
        SELECT exam_number FROM faheem_mvp.yearly_exam_identities WHERE academic_record_id=%s AND academic_year_id=%s FOR UPDATE
    """, (record, year)), 422)
    current = one("SELECT * FROM faheem_mvp.year_end_inputs WHERE academic_record_id=%s AND academic_year_id=%s", (record, year))
    if current and current["study_year_id"] == study_year and current["completeness_ref"] == evidence:
        return
    execute("""
        INSERT INTO faheem_mvp.year_end_inputs (academic_record_id,academic_year_id,study_year_id,completeness_ref)
        VALUES (%s,%s,%s,%s) ON CONFLICT (academic_record_id,academic_year_id) DO UPDATE
        SET study_year_id=excluded.study_year_id,completeness_ref=excluded.completeness_ref,confirmed_at=now()
    """, (record, year, study_year, evidence))
    invalidate(record)
    version = one("SELECT input_revision FROM faheem_mvp.derived_academic_states WHERE academic_record_id=%s", (record,))["input_revision"]
    emit("YearEndEvidenceUpdated", f"year-end:{record}:{year}:{version}", {"record_ids": [record]})
    audit("year_end_completeness_confirmed", actor, f"{record}:{year}", evidence)
