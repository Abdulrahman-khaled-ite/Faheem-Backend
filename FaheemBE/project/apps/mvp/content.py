import hmac
import re
import unicodedata
from base64 import b64encode
from datetime import timedelta
from time import monotonic
from uuid import UUID, uuid4

import httpx
from django.db import transaction
from django.utils.timezone import now
from google.auth.exceptions import GoogleAuthError

from .admin_access import allows
from .drive import GoogleDrive, change_availability, check_placement, missing_availability
from .http import rate_limit
from .identity import EVIDENCE, audit, student_query
from .ingestion import IMPORT_AGING_LIMIT, official_work_pending
from .publication import emit
from .service_auth import request_json
from .support import (
    Rejected, arabic_key, config, digest, digits, encoded, execute, insert, json_value, like_pattern, one, private_path,
    query, recovery_held, require,
)


_ELIGIBLE = """m.withdrawn_at IS NULL AND NOT EXISTS (
    SELECT 1 FROM faheem_mvp.source_revisions r JOIN faheem_mvp.drive_files f ON f.id=r.file_id
    JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id WHERE r.id=m.source_revision_id
    AND (NOT root.active OR f.availability IN ('deleted', 'withdrawn'))
)"""

_VISIBLE_RESOURCE = f"""r.state='published' AND r.approved_at IS NOT NULL AND r.withdrawn_at IS NULL AND (
    (r.kind='software' AND faheem_mvp.software_link_host(r.url)=ANY(%s::text[]))
    OR (r.kind='zanqa' AND m.course_id=r.course_id AND m.archived_at IS NULL AND {_ELIGIBLE})
)"""
RESOURCE_MAX_PAGE = 1000

ZANQA_SECTIONS = {
    "experiences": "تجارب الطلاب",
    "notes": "ملخصات مركّزة",
    "key_files": "ملفات أساسية",
    "past_questions": "أسئلة دورات متكررة",
    "concepts": "مفاهيم أساسية",
}

MATERIAL_TYPES = {
    "lecture": "محاضرة", "slides": "شرائح", "exercise": "تمارين", "reference": "مرجع", "summary": "ملخّص",
}

SOURCE_CLASSES = {
    "faculty": "مصدر رسمي من الكلية",
    "contribution": "مساهمة طلابية",
}

_STUDY_ACTIONS = {
    "recall": "استرجع الفكرة الواردة في المقتطف من الذاكرة.",
    "explain": "اشرح المقتطف بكلماتك وقارن شرحك بالمصدر.",
    "apply": "طبّق الفكرة الواردة في المقتطف على مثال من المصدر.",
    "check": "تحقق من فهمك بالإجابة عن سؤال تضعه حول المقتطف.",
}
_GUIDE_STAGE_LIMIT = timedelta(minutes=2)

def _library_filter(*, course=None, academic_year=None, study_year=None, search="", archive=False, category=None,
                    department=None, semester=None):
    base = f"""
        FROM faheem_mvp.educational_materials m JOIN faheem_mvp.courses c ON c.id=m.course_id LEFT JOIN faheem_mvp.academic_years y ON y.id=m.academic_year_id
        WHERE {_ELIGIBLE} AND (%s::bigint IS NULL OR m.course_id=%s)
          AND (%s::bigint IS NULL OR m.academic_year_id=%s)
          AND (%s::smallint IS NULL OR c.original_study_year_id=%s) AND (%s='' OR m.search_title LIKE %s)
          AND (%s OR m.archived_at IS NULL) AND (%s::text IS NULL OR m.category=%s)
          AND ((%s::text IS NULL AND %s::smallint IS NULL) OR EXISTS (
              SELECT 1 FROM faheem_mvp.curriculum_courses cc WHERE cc.course_id=c.id
              AND (%s::text IS NULL OR cc.department_code=%s) AND (%s::smallint IS NULL OR cc.semester=%s)))
    """
    params = (course, course, academic_year, academic_year, study_year, study_year, search, "%" + like_pattern(search) + "%",
              archive, category, category, department, semester, department, department, semester, semester)
    return base, params


def catalogue(course=None, academic_year=None, study_year=None, search="", page=1, archive=False, category=None,
              department=None, semester=None, per_page=25, *, session_token=None):
    require(config("content_reads"), 503)
    require(study_year is None or 1 <= study_year <= 5, 422)
    require(semester is None or semester in (1, 2), 422)
    require(1 <= page <= 100_000 and 1 <= per_page <= 25, 422)
    base, params = _library_filter(course=course, academic_year=academic_year, study_year=study_year, search=search,
                                   archive=archive, category=category, department=department, semester=semester)
    order = "study_year,course,start_year DESC,title,id"
    rows = student_query(f"""
        WITH eligible AS (
            SELECT m.id,m.course_id,m.title,m.category,m.source_class,m.attribution,m.published_at,m.archived_at,
                   c.name AS course,c.original_study_year_id AS study_year,y.label AS academic_year,y.start_year,
                   contrib.created_at AS submitted_at
            FROM faheem_mvp.educational_materials m JOIN faheem_mvp.courses c ON c.id=m.course_id
            LEFT JOIN faheem_mvp.academic_years y ON y.id=m.academic_year_id
            LEFT JOIN faheem_mvp.contributions contrib ON contrib.material_id=m.id
            WHERE {base.split(' WHERE ', 1)[1]}
        ), page AS (
            SELECT * FROM eligible ORDER BY {order} LIMIT %s OFFSET %s
        )
        SELECT page.*,totals.total,row_number() OVER (ORDER BY {order}) AS position
        FROM (SELECT count(*) AS total FROM eligible) totals LEFT JOIN page ON TRUE
    """, (*params, per_page, (page - 1) * per_page), session_token=session_token)
    count = rows[0]["total"]
    results = [row for row in rows if row["id"] is not None]
    results.sort(key=lambda row: row["position"])
    for row in results:
        del row["position"], row["start_year"], row["total"]
    return {"data": results, "total": count, "current_page": page, "per_page": per_page,
            "last_page": max(1, (count + per_page - 1) // per_page)}


def library_navigation(study_year=None, *, course=None, academic_year=None, archive=True, category=None,
                       department=None, semester=None):
    require(config("content_reads"), 503)
    require(study_year is None or 1 <= study_year <= 5, 422)
    require(semester is None or semester in (1, 2), 422)
    shared = {"archive": archive, "category": category, "department": department, "semester": semester}
    year_root, year_params = _library_filter(**shared)
    sy_rows = query("SELECT c.original_study_year_id AS id,count(m.id) AS total " + year_root
                    + " GROUP BY c.original_study_year_id ORDER BY id", year_params)
    course_root, course_params = _library_filter(study_year=study_year, academic_year=academic_year, **shared)
    course_rows = query("SELECT c.id,c.name,c.original_study_year_id AS study_year,count(m.id) AS total " + course_root
                        + " GROUP BY c.id,c.name,c.original_study_year_id ORDER BY study_year,c.name,c.id LIMIT 500", course_params)
    calendar_root, calendar_params = _library_filter(course=course, study_year=study_year, **shared)
    yr_rows = query("SELECT y.id,y.label,y.start_year,count(m.id) AS total " + calendar_root
                    + " AND y.id IS NOT NULL GROUP BY y.id,y.label,y.start_year ORDER BY y.start_year DESC LIMIT 100", calendar_params)
    departments = query("SELECT code,name FROM faheem_mvp.departments ORDER BY name,code")
    return {
        "study_years": [{"id": row["id"]} for row in sy_rows],
        "courses": [{"id": row["id"], "name": row["name"], "study_year": row["study_year"]} for row in course_rows],
        "academic_years": [{"id": row["id"], "label": row["label"], "start_year": row["start_year"]} for row in yr_rows],
        "departments": departments,
        "branch_counts": {
            "study_years": {str(row["id"]): row["total"] for row in sy_rows},
            "courses": {str(row["id"]): row["total"] for row in course_rows},
            "academic_years": {str(row["id"]): row["total"] for row in yr_rows},
        },
    }


def _material(material_id):
    return one(f"SELECT m.* FROM faheem_mvp.educational_materials m WHERE m.id=%s AND {_ELIGIBLE}", (material_id,))


def download_material(material_id, drive=None):
    require(config("content_reads"), 503)
    material = _material(material_id)
    require(material, 404)
    drive = drive or GoogleDrive(budget_seconds=20)
    provider, checksum, size = (material[key] for key in ("provider_id", "digest", "byte_size"))
    body = None
    try:
        if drive.verified_copy(provider, checksum, size):
            body = drive.bytes(provider, managed=True)
    except (GoogleAuthError, OSError, RuntimeError, ValueError, httpx.HTTPError):
        pass
    current = _material(material_id)
    require(current, 404)
    require((provider, checksum, size) == (current["provider_id"], current["digest"], current["byte_size"]),
            503, "MANAGED_COPY_UNAVAILABLE")
    if body is None or len(body) != size or not hmac.compare_digest(checksum, digest(body)):
        observed_at = now()
        interval = int(observed_at.timestamp()) // 900
        emit("ManagedMaterialCopyCheckRequested", f"material-copy-check:{material_id}:{interval}",
             {"material_id": material_id, "observed_at": observed_at.isoformat()})
        raise Rejected(503, "MANAGED_COPY_UNAVAILABLE")
    return body


def _software_hosts():
    return [host.lower() for host in config("software_hosts")]


def _resource_navigation(rows, page, page_size):
    return {"items": rows[:page_size], "previous": page - 1 if page > 1 else None,
            "next": page + 1 if len(rows) > page_size and page < RESOURCE_MAX_PAGE else None}


def resources(course=None, kind=None, *, academic_year=None, search="", page=1, page_size=24):
    require(config("content_reads"), 503)
    require(1 <= page <= RESOURCE_MAX_PAGE and 1 <= page_size <= 100 and len(search) <= 100, 422)
    pattern = "%" + re.sub(r"([\\%_])", r"\\\1", search) + "%"
    rows = query(f"""
        SELECT r.id,r.kind,r.title,r.description,r.url,r.material_id,m.source_class,c.name AS course,r.course_id,
               r.software_platform,r.software_version,r.software_requirements,r.setup_steps,r.zanqa_section,r.revision_day,
               faheem_mvp.software_link_host(r.url) AS software_host,
               m.attribution,y.label AS academic_year,att_m.id AS attachment_material_id
        FROM faheem_mvp.course_resources r JOIN faheem_mvp.courses c ON c.id=r.course_id
        LEFT JOIN faheem_mvp.educational_materials m ON m.id=r.material_id
        LEFT JOIN faheem_mvp.academic_years y ON y.id=m.academic_year_id
        LEFT JOIN faheem_mvp.contributions att ON att.id=r.software_attachment_id
        LEFT JOIN faheem_mvp.educational_materials att_m ON att_m.id=att.material_id AND att_m.withdrawn_at IS NULL
        WHERE (%s::bigint IS NULL OR r.course_id=%s) AND (%s::text IS NULL OR r.kind=%s)
        AND (%s::bigint IS NULL OR (r.kind='software' AND (r.academic_year_id IS NULL OR r.academic_year_id=%s)) OR m.academic_year_id=%s)
        AND (%s='' OR r.title ILIKE %s OR r.description ILIKE %s OR c.name ILIKE %s)
        AND {_VISIBLE_RESOURCE}
        ORDER BY r.revision_day NULLS LAST,r.kind,r.title,r.id LIMIT %s OFFSET %s
    """, (course, course, kind, kind, academic_year, academic_year, academic_year, search, pattern, pattern, pattern,
          _software_hosts(), page_size + 1, (page - 1) * page_size))
    return _resource_navigation(rows, page, page_size)


def software_courses():
    require(config("content_reads"), 503)
    return query("""
        SELECT c.id,c.name FROM faheem_mvp.courses c WHERE EXISTS (
            SELECT 1 FROM faheem_mvp.course_resources r WHERE r.course_id=c.id AND r.kind='software'
              AND r.approved_at IS NOT NULL AND r.withdrawn_at IS NULL
              AND faheem_mvp.software_link_host(r.url)=ANY(%s::text[])
        ) ORDER BY c.name,c.id
    """, (_software_hosts(),))


def zanqa_years(course):
    require(config("content_reads"), 503)
    return query(f"""
        SELECT DISTINCT y.id,y.label,y.start_year FROM faheem_mvp.course_resources r
        JOIN faheem_mvp.educational_materials m ON m.id=r.material_id AND m.course_id=r.course_id
        JOIN faheem_mvp.academic_years y ON y.id=m.academic_year_id
        WHERE r.course_id=%s AND r.kind='zanqa' AND r.approved_at IS NOT NULL AND r.withdrawn_at IS NULL
          AND m.archived_at IS NULL AND {_ELIGIBLE}
        ORDER BY y.start_year DESC,y.id
    """, (course,))


def curated_resources(actor, course, page):
    require(allows(actor, "content"), 403)
    require(1 <= page <= RESOURCE_MAX_PAGE, 422)
    page_size = 10
    rows = query(f"""
        SELECT r.id,r.kind,r.title,CASE WHEN r.withdrawn_at IS NOT NULL THEN 'withdrawn'
            WHEN {_VISIBLE_RESOURCE} THEN 'visible' ELSE 'hidden' END AS state
        FROM faheem_mvp.course_resources r LEFT JOIN faheem_mvp.educational_materials m ON m.id=r.material_id
        WHERE r.course_id=%s ORDER BY r.title,r.id LIMIT %s OFFSET %s
    """, (_software_hosts(), course, page_size + 1, (page - 1) * page_size))
    return _resource_navigation(rows, page, page_size)


def publish_teaching(drive, root, provider_id, version):
    if not config("content_publication"):
        return "superseded"
    teaching = one("SELECT * FROM faheem_mvp.teaching_roots WHERE root_id=%s", (root["id"],))
    if not teaching:
        return "superseded"
    row = one("""
        SELECT r.*,f.id AS drive_file_id,f.scope_id,f.name FROM faheem_mvp.source_revisions r
        JOIN faheem_mvp.source_metadata_observations o ON o.revision_id=r.id
        JOIN faheem_mvp.drive_files f ON f.id=r.file_id WHERE f.provider_id=%s AND f.root_id=%s
        AND f.availability='available' AND o.provider_version=%s
    """, (provider_id, root["id"], version))
    if not row:
        return "superseded"
    existing = one("SELECT id,provider_id,title,archived_at,withdrawn_at FROM faheem_mvp.educational_materials WHERE source_revision_id=%s",
                   (row["id"],))
    if existing and existing["withdrawn_at"]:
        return "superseded"
    if existing and not existing["archived_at"]:
        if existing["title"] != row["name"]:
            execute("""
                UPDATE faheem_mvp.educational_materials SET title=%s,search_title=%s
                WHERE id=%s AND withdrawn_at IS NULL
            """, (row["name"], arabic_key(row["name"]), existing["id"]))
            audit("faculty_material_renamed", None, existing["id"], teaching["rights_ref"])
        return "published"
    path = private_path("snapshots", row["snapshot_ref"] + ".pdf")
    metadata = drive.metadata(provider_id)
    if not metadata:
        if missing_availability(drive, provider_id) == "deleted":
            change_availability({"id": row["drive_file_id"], "scope_id": row["scope_id"]}, "deleted")
            return "superseded"
        return "queued"
    if metadata.get("trashed"):
        change_availability({"id": row["drive_file_id"], "scope_id": row["scope_id"]}, "deleted")
        return "superseded"
    if str(metadata.get("version")) != str(version):
        return "superseded"
    if not check_placement(drive, root["id"], metadata):
        change_availability({"id": row["drive_file_id"], "scope_id": row["scope_id"]}, "withdrawn")
        return "superseded"
    if not path.is_file():
        return "queued"
    body = path.read_bytes()
    if not hmac.compare_digest(row["digest"], digest(body)):
        return "blocked"
    if not existing:
        require(config("ingestion_token"), 503, "PDF_VALIDATION_UNCONFIGURED")
        checked = request_json(config("ingestion_url"), "/v1/validate-pdf", config("ingestion_token"),
            {"pdf": b64encode(body).decode("ascii"), "pdf_digest": row["digest"]},
            timeout=httpx.Timeout(30, connect=3))
        if checked.status_code == 422:
            return "blocked"
        checked.raise_for_status()
        validation = checked.json()
        if not isinstance(validation, dict) or validation.get("pdf_digest") != row["digest"] or validation.get("safe") is not True:
            return "blocked"
    if existing:
        if not drive.verified_copy(existing["provider_id"], row["digest"], row["byte_size"]):
            return "queued"
        provider = existing["provider_id"]
    else:
        provider = drive.stage_copy(row["snapshot_ref"], body)
    with transaction.atomic():
        current = one("""
            SELECT f.id FROM faheem_mvp.drive_files f JOIN faheem_mvp.faculty_roots root ON root.id=f.root_id
            WHERE f.provider_id=%s AND f.root_id=%s AND root.active AND f.availability='available'
            AND %s=(SELECT max(o.provider_version) FROM faheem_mvp.source_metadata_observations o WHERE o.file_id=f.id)
            FOR UPDATE OF f
        """, (provider_id, root["id"], version))
        if not current:
            if not existing:
                insert("retired_managed_files", {"provider_id": provider}, ignore=True)
            return "superseded"
        if existing:
            if not execute("""
                UPDATE faheem_mvp.educational_materials SET archived_at=NULL,title=%s,search_title=%s
                WHERE id=%s AND withdrawn_at IS NULL
            """, (row["name"], arabic_key(row["name"]), existing["id"])):
                return "superseded"
            audit("faculty_material_published", None, existing["id"], teaching["rights_ref"])
        else:
            material_id = uuid4()
            if not insert("educational_materials", {"id": material_id, "course_id": teaching["course_id"],
                "academic_year_id": root["academic_year_id"], "source_revision_id": row["id"], "provider_id": provider,
                "source_class": "faculty", "category": teaching["category"], "rights_ref": teaching["rights_ref"],
                "title": row["name"], "search_title": arabic_key(row["name"]), "attribution": "كلية الهندسة المعلوماتية",
                "digest": row["digest"], "byte_size": row["byte_size"]}, ignore=True):
                return "published"
            audit("faculty_material_published", None, material_id, teaching["rights_ref"])
        archived = query("""
            UPDATE faheem_mvp.educational_materials SET archived_at=now()
            WHERE archived_at IS NULL AND withdrawn_at IS NULL AND source_revision_id IN (
                SELECT id FROM faheem_mvp.source_revisions WHERE file_id=%s AND id<>%s
            ) RETURNING id
        """, (current["id"], row["id"]))
        for old in archived:
            execute("UPDATE faheem_mvp.guide_requests SET state='source_only',result=NULL,plan=NULL WHERE source_ids @> %s",
                    (json_value([old["id"]]),))
            audit("faculty_material_archived", None, old["id"], teaching["rights_ref"])
    return "published"


def queue_teaching(_drive, root, provider_id, version):
    execute("""
        INSERT INTO faheem_mvp.faculty_material_jobs (observation_id)
        SELECT o.id FROM faheem_mvp.source_metadata_observations o JOIN faheem_mvp.drive_files f ON f.id=o.file_id
        WHERE f.root_id=%s AND f.provider_id=%s AND o.provider_version=%s AND o.revision_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """, (root["id"], provider_id, version))


@transaction.atomic
def _reserve_teaching(*, aged_only):
    job = one("""
        SELECT j.*,f.provider_id,f.root_id,o.provider_version FROM faheem_mvp.faculty_material_jobs j
        JOIN faheem_mvp.source_metadata_observations o ON o.id=j.observation_id
        JOIN faheem_mvp.drive_files f ON f.id=o.file_id WHERE j.state IN ('queued','running') AND j.next_attempt_at<=now()
        AND (j.lease_until IS NULL OR j.lease_until<=now())
        AND (NOT %s OR o.observed_at<=statement_timestamp()-%s)
        ORDER BY o.observed_at,j.next_attempt_at,j.observation_id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
    """, (aged_only, IMPORT_AGING_LIMIT))
    if job:
        job["attempts"] += 1
        execute("""
            UPDATE faheem_mvp.faculty_material_jobs SET state='running',attempts=%s,lease_until=now()+interval '3 minutes'
            WHERE observation_id=%s
        """, (job["attempts"], job["observation_id"]))
    return job


def process_teaching(drive=None):
    if recovery_held() or not config("content_publication"):
        return
    drive = drive or GoogleDrive()
    for _ in range(5):
        official_pending = official_work_pending()
        job = _reserve_teaching(aged_only=official_pending)
        if not job:
            break
        root = one("SELECT * FROM faheem_mvp.faculty_roots WHERE id=%s AND active", (job["root_id"],))
        reason = None
        try:
            state = publish_teaching(drive, root, job["provider_id"], job["provider_version"]) if root else "superseded"
        except (OSError, ValueError, RuntimeError, httpx.HTTPError, Rejected):
            state, reason = "queued", "TEACHING_DEPENDENCY_UNAVAILABLE"
        if state == "queued":
            reason = reason or "TEACHING_SOURCE_UNAVAILABLE"
        elif state == "blocked":
            reason = "TEACHING_PDF_UNVERIFIED"
        next_attempt = now() + timedelta(seconds=min(900, 15 * 2 ** min(6, job["attempts"] - 1)))
        execute("""
            UPDATE faheem_mvp.faculty_material_jobs SET state=%s,reason=%s,next_attempt_at=%s,lease_until=NULL,updated_at=now()
            WHERE observation_id=%s AND attempts=%s AND state='running'
        """, (state, reason, next_attempt, job["observation_id"], job["attempts"]))
        if official_pending:
            break


@transaction.atomic
def withdraw(material, actor, evidence):
    current = one("SELECT withdrawn_at,provider_id FROM faheem_mvp.educational_materials WHERE id=%s FOR UPDATE", (material,))
    require(current, 404)
    if current["withdrawn_at"]:
        return
    execute("UPDATE faheem_mvp.educational_materials SET withdrawn_at=now(),excerpt=NULL,ai_approved_at=NULL WHERE id=%s", (material,))
    execute("UPDATE faheem_mvp.contributions SET state='withdrawn' WHERE material_id=%s", (material,))
    execute("UPDATE faheem_mvp.course_resources SET state='withdrawn',withdrawn_at=now() WHERE material_id=%s AND withdrawn_at IS NULL",
            (material,))
    execute("UPDATE faheem_mvp.guide_requests SET state='unavailable',result=NULL,plan=NULL WHERE source_ids @> %s", (json_value([str(material)]),))
    audit("material_withdrawn", actor, material, evidence)


@transaction.atomic
def curate(actor, course, kind, reference, title, approval, description="", *, platform=None, version=None, requirements=None,
           zanqa_section=None, revision_day=None):
    require(allows(actor, "content") and EVIDENCE.fullmatch(approval), 403)
    require(config("content_publication"), 503)
    require(3 <= len(title) <= 150 and len(description) <= 500
            and one("SELECT 1 FROM faheem_mvp.courses WHERE id=%s", (course,)), 422)
    if kind == "software":
        require(all(not value or (len(value) <= maximum and value.isprintable()) for value, maximum in
                    [(platform, 100), (version, 100), (requirements, 500)]), 422)
        host = one("SELECT faheem_mvp.software_link_host(%s) AS host", (reference,))["host"]
        require(host is not None and host in _software_hosts(), 422, "SOFTWARE_HOST_UNAPPROVED")
    else:
        require(kind == "zanqa" and (zanqa_section is None or zanqa_section in ZANQA_SECTIONS)
                and (revision_day is None or revision_day in (1, 2, 3)), 422)
        try:
            reference = str(UUID(reference))
        except ValueError:
            require(False, 422)
        material = _material(reference)
        require(material and material["course_id"] == course, 422)
    resource = insert("course_resources", {"id": uuid4(), "course_id": course, "kind": kind, "state": "published", "title": title,
        "description": description, "url": reference if kind == "software" else None,
        "material_id": reference if kind == "zanqa" else None, "approval_ref": approval,
        "approved_by": actor, "approved_at": now(),
        "software_platform": platform if kind == "software" else None,
        "software_version": version if kind == "software" else None,
        "software_requirements": requirements if kind == "software" else None,
        "zanqa_section": zanqa_section if kind == "zanqa" else None,
        "revision_day": revision_day if kind == "zanqa" else None}, returning="id")
    audit("course_resource_approved", actor, resource, approval)
    return resource


@transaction.atomic
def submit_software_guide(account, course, title, reference, description="", *, platform=None, version=None,
                          requirements=None, setup_steps=None, attachment_contribution_id=None, academic_year=None):
    require(config("contribution_policy"), 503)
    rate_limit(f"software-submit:{account}", 5)
    title = title.strip()
    description = (description or "").strip()
    steps = [step.strip() for step in (setup_steps or ()) if isinstance(step, str) and step.strip()]
    require(3 <= len(title) <= 150 and len(description) <= 500 and 1 <= len(steps) <= 20
            and all(3 <= len(step) <= 300 and step.isprintable() for step in steps)
            and one("SELECT 1 FROM faheem_mvp.courses WHERE id=%s", (course,)), 422)
    require(all(not value or (len(value) <= maximum and value.isprintable()) for value, maximum in
                [(platform, 100), (version, 100), (requirements, 500)]), 422)
    host = one("SELECT faheem_mvp.software_link_host(%s) AS host", (reference,))["host"]
    require(host is not None and host in _software_hosts(), 422, "SOFTWARE_HOST_UNAPPROVED")
    year_id = _offering_year(course, academic_year) if academic_year is not None else None
    if attachment_contribution_id is not None:
        att = one("SELECT id FROM faheem_mvp.contributions WHERE id=%s AND account_id=%s AND course_id=%s AND state<>'rejected'",
                  (attachment_contribution_id, account, course))
        require(att, 422)
    resource = insert("course_resources", {
        "id": uuid4(), "account_id": account, "course_id": course, "kind": "software", "state": "submitted",
        "title": title, "description": description, "url": reference,
        "software_platform": platform or None, "software_version": version or None,
        "software_requirements": requirements or None, "setup_steps": json_value(steps),
        "software_attachment_id": attachment_contribution_id, "academic_year_id": year_id,
    }, returning="id")
    emit("AdministrativeNotificationRequired", f"software-guide:{resource}",
         {"code": "CONTRIBUTION_READY", "operation_id": resource, "recipient_scope": "content"})
    audit("software_guide_submitted", account, resource)
    return resource


@transaction.atomic
def moderate_resource(actor, resource, evidence, action):
    require(allows(actor, "content") and EVIDENCE.fullmatch(evidence), 403)
    require(action in {"approve", "reject", "withdraw"}, 422)
    if action == "withdraw":
        return withdraw_resource(actor, resource, evidence)
    current = one("SELECT state,kind,software_attachment_id FROM faheem_mvp.course_resources WHERE id=%s FOR UPDATE", (resource,))
    require(current and current["state"] == "submitted", 409)
    if action == "approve" and current["software_attachment_id"]:
        att = one("""
            SELECT c.state,m.withdrawn_at FROM faheem_mvp.contributions c
            LEFT JOIN faheem_mvp.educational_materials m ON m.id=c.material_id
            WHERE c.id=%s
        """, (current["software_attachment_id"],))
        require(att and att["state"] == "published" and not att["withdrawn_at"], 409, "ATTACHMENT_NOT_PUBLISHED")
    if action == "approve":
        execute("""
            UPDATE faheem_mvp.course_resources
            SET state='published',reviewed_by=%s,approved_by=%s,approval_ref=%s,approved_at=now()
            WHERE id=%s
        """, (actor, actor, evidence, resource))
        audit("course_resource_approved", actor, resource, evidence)
    else:
        execute("""
            UPDATE faheem_mvp.course_resources SET state='rejected',reviewed_by=%s,approval_ref=%s
            WHERE id=%s
        """, (actor, evidence, resource))
        audit("course_resource_rejected", actor, resource, evidence)


@transaction.atomic
def withdraw_resource(actor, resource, evidence):
    require(allows(actor, "content") and EVIDENCE.fullmatch(evidence), 403)
    require(execute("""
        UPDATE faheem_mvp.course_resources SET state='withdrawn',withdrawn_at=now() WHERE id=%s AND withdrawn_at IS NULL
    """, (resource,)), 404)
    audit("course_resource_withdrawn", actor, resource, evidence)


@transaction.atomic
def approve_excerpt(material, actor, evidence, excerpt):
    require(config("guide_generation") and 10 <= len(excerpt) <= 4000
            and not re.search(r"[0-9]{7,}|@", digits(excerpt))
            and not any(unicodedata.category(char) == "Cc" for char in excerpt), 422)
    require(_material(material), 404)
    require(execute("""
        UPDATE faheem_mvp.educational_materials SET excerpt=%s,ai_approved_at=now()
        WHERE id=%s AND withdrawn_at IS NULL AND ai_approved_at IS NULL
    """, (excerpt, material)), 409)
    audit("guide_excerpt_approved", actor, material, evidence)


def submit_contribution(account, course, title, rights, file_id, *, year=None, category="summary", attribution_consent=True):
    require(config("contribution_policy"), 503)
    require(one("SELECT 1 FROM faheem_mvp.courses WHERE id=%s", (course,)), 422)
    require(category in {"summary", "reference"}, 422)
    require(one("SELECT count(*) AS total FROM faheem_mvp.contributions WHERE account_id=%s AND created_at>now()-interval '1 day'",
                (account,))["total"] < 20, 429, "CONTRIBUTION_QUOTA_EXCEEDED")
    academic_year = _offering_year(course, year) if year is not None else None
    entry = insert("contributions", {"id": uuid4(), "account_id": account, "course_id": course,
        "title": title, "rights_ref": rights, "telegram_file_id": file_id,
        "academic_year_id": academic_year, "category": category,
        "attribution_consent": bool(attribution_consent)}, returning="id")
    emit("AdministrativeNotificationRequired", f"contribution:{entry}",
         {"code": "CONTRIBUTION_READY", "operation_id": entry, "recipient_scope": "content"})
    return entry


def contribution_history(account, page=1, *, entry=None):
    require(config("contribution_policy"), 503)
    require(1 <= page <= 1000, 422)
    entries = query("""
        SELECT e.id,e.title,e.category,e.state,e.created_at,c.name AS course,m.id AS material_id
        FROM faheem_mvp.contributions e JOIN faheem_mvp.courses c ON c.id=e.course_id
        LEFT JOIN faheem_mvp.educational_materials m ON m.id=e.material_id AND m.withdrawn_at IS NULL
        WHERE e.account_id=%s AND (%s::uuid IS NULL OR e.id=%s)
        ORDER BY e.created_at DESC,e.id LIMIT 11 OFFSET %s
    """, (account, entry, entry, (page - 1) * 10))
    if entry is not None:
        require(entries, 404)
        return entries[0]
    return {"items": entries[:10], "page": page, "has_more": len(entries) > 10}


def _tip_text(title, body):
    title, body = title.strip(), body.replace("\r\n", "\n").strip()
    require(3 <= len(title) <= 150 and 10 <= len(body) <= 2000
            and not any(unicodedata.category(char) in {"Cc", "Cf"} for char in title)
            and not any(unicodedata.category(char) in {"Cc", "Cf"} and char != "\n" for char in body), 422)
    return title, body


def _offering_year(course, year):
    offering = one("""
        SELECT o.academic_year_id FROM faheem_mvp.course_offerings o JOIN faheem_mvp.academic_years y ON y.id=o.academic_year_id
        WHERE o.course_id=%s AND y.start_year=%s
    """, (course, year))
    require(offering, 422)
    return offering["academic_year_id"]


@transaction.atomic
def create_tip(account, course, year, rights, title, body):
    require(config("contribution_policy"), 503)
    rate_limit(f"tip-create:{account}", 5)
    title, body = _tip_text(title, body)
    require(re.fullmatch(r"[A-Za-z0-9_.:/-]{3,150}", rights), 422)
    if year is not None:
        year_id = _offering_year(course, year)
    else:
        require(one("SELECT 1 FROM faheem_mvp.courses WHERE id=%s", (course,)), 422)
        year_id = None
    entry = insert("study_tips", {
        "id": uuid4(), "account_id": account, "course_id": course, "academic_year_id": year_id,
        "title": title, "body": body, "rights_ref": rights,
    }, returning="id")
    audit("study_tip_drafted", account, entry, rights)
    return entry


@transaction.atomic
def edit_tip(account, entry, title, body):
    require(config("contribution_policy"), 503)
    title, body = _tip_text(title, body)
    require(execute("""
        UPDATE faheem_mvp.study_tips SET title=%s,body=%s,state='draft',updated_at=now(),reviewed_by=NULL,review_ref=NULL
        WHERE id=%s AND account_id=%s AND state IN ('draft','rejected')
    """, (title, body, entry, account)), 409)
    audit("study_tip_edited", account, entry)


@transaction.atomic
def submit_tip(account, entry):
    require(config("contribution_policy"), 503)
    require(execute("""
        UPDATE faheem_mvp.study_tips SET state='submitted',updated_at=now() WHERE id=%s AND account_id=%s AND state='draft'
    """, (entry, account)), 409)
    audit("study_tip_submitted", account, entry)
    fingerprint = one("SELECT updated_at FROM faheem_mvp.study_tips WHERE id=%s", (entry,))["updated_at"]
    emit("AdministrativeNotificationRequired", f"study-tip:{entry}:{fingerprint.isoformat()}",
         {"code": "STUDY_TIP_READY", "operation_id": entry, "recipient_scope": "content"})


@transaction.atomic
def moderate_tip(actor, entry, evidence, action):
    require(config("contribution_policy"), 503)
    require(action in {"approve", "reject", "withdraw"}, 422)
    target = {"approve": "published", "reject": "rejected", "withdraw": "withdrawn"}[action]
    prior = "published" if action == "withdraw" else "submitted"
    require(execute("""
        UPDATE faheem_mvp.study_tips SET state=%s,updated_at=now(),reviewed_by=%s,review_ref=%s,
          published_at=CASE WHEN %s='published' THEN now() ELSE published_at END,
          withdrawn_at=CASE WHEN %s='withdrawn' THEN now() ELSE NULL END
        WHERE id=%s AND state=%s
    """, (target, actor, evidence, target, target, entry, prior)), 409)
    audit(f"study_tip_{target}", actor, entry, evidence)


def owned_tips(account):
    return query("""
        SELECT t.id,t.title,t.body,t.state,t.course_id,c.name AS course_name,
               y.label AS academic_year,t.created_at,t.updated_at
        FROM faheem_mvp.study_tips t
        LEFT JOIN faheem_mvp.courses c ON c.id=t.course_id
        LEFT JOIN faheem_mvp.academic_years y ON y.id=t.academic_year_id
        WHERE t.account_id=%s ORDER BY t.updated_at DESC,t.id LIMIT 25
    """, (account,))


def published_tips(course):
    require(config("content_reads"), 503)
    return query("""
        SELECT t.id,t.title,t.body,y.label AS academic_year,t.published_at
        FROM faheem_mvp.study_tips t LEFT JOIN faheem_mvp.academic_years y ON y.id=t.academic_year_id
        WHERE t.state='published' AND t.course_id=%s ORDER BY t.published_at DESC,t.id LIMIT 25
    """, (course,))


@transaction.atomic
def report_material(account, material, reason):
    require(config("content_reads"), 503)
    require(reason in {"rights", "incorrect", "privacy", "other"} and _material(material), 422)
    rate_limit(f"material-report:{account}", 5)
    report = insert("material_reports", {"id": uuid4(), "account_id": account, "material_id": material, "reason": reason},
                    ignore=True, returning="id")
    require(report, 409, "REPORT_ALREADY_PENDING")
    emit("AdministrativeNotificationRequired", f"material-report:{report}",
         {"code": "MATERIAL_REPORT_READY", "operation_id": report, "recipient_scope": "content"})
    return report


@transaction.atomic
def resolve_material_report(actor, report, action, evidence):
    require(action in {"withdraw", "dismiss"}, 422)
    pending = one("SELECT material_id FROM faheem_mvp.material_reports WHERE id=%s AND state='submitted' FOR UPDATE", (report,))
    require(pending, 409)
    if action == "withdraw":
        withdraw(pending["material_id"], actor, evidence)
    state = "resolved" if action == "withdraw" else "dismissed"
    execute("UPDATE faheem_mvp.material_reports SET state=%s,reviewed_at=now() WHERE id=%s", (state, report))
    audit(f"material_report_{state}", actor, report, evidence)


@transaction.atomic
def review_contribution(actor, entry, evidence, approved):
    require(config("contribution_policy"), 503)
    state = "approved" if approved else "rejected"
    require(execute("""
        UPDATE faheem_mvp.contributions SET state=%s,reviewed_by=%s,review_ref=%s WHERE id=%s AND state='submitted'
        AND (NOT %s OR (previewed_by=%s AND preview_digest IS NOT NULL))
    """, (state, actor, evidence, entry, approved, actor)), 409)
    audit(f"contribution_{state}", actor, entry, evidence)


def _scanned_contribution(item, telegram):
    if not all(config(key) for key in ("contribution_policy", "scanner_url", "scanner_token")):
        return None
    state, checksum = "unavailable", None
    try:
        body = telegram.pdf(item["telegram_file_id"])
        if body is not None:
            checksum = digest(body)
            result = httpx.post(config("scanner_url").rstrip("/") + "/v1/scan",
                                headers={"Authorization": f"Bearer {config('scanner_token')}",
                                         "Content-Type": "application/pdf"}, content=body, timeout=25)
            if result.is_success:
                state = "unverified"
                scan = result.json()
                if isinstance(scan, dict) and scan.get("digest") == checksum and type(scan.get("clean")) is bool:
                    state = "clean" if scan["clean"] else "rejected"
    except (httpx.HTTPError, ValueError):
        pass
    with transaction.atomic():
        changed = execute("""
            UPDATE faheem_mvp.contributions SET scanner_state=%s,scanner_digest=%s,scanned_at=now(),
                state=CASE WHEN %s='rejected' THEN 'rejected' ELSE state END WHERE id=%s AND state=%s
        """, (state, checksum if state in {"clean", "rejected"} else None, state, item["id"], item["state"]))
        if changed and state == "rejected":
            audit("contribution_scanner_rejected", None, item["id"])
    return (body, checksum) if changed and state == "clean" else None


def preview_contribution(actor, entry, telegram):
    from .admin_access import allows

    require(allows(actor, "content") and not recovery_held(), 403)
    item = one("""
        SELECT id,state,telegram_file_id FROM faheem_mvp.contributions WHERE id=%s AND state='submitted'
    """, (entry,))
    if not item or not (scanned := _scanned_contribution(item, telegram)) or not allows(actor, "content"):
        return False
    body, checksum = scanned
    if recovery_held() or telegram.document(actor, body, filename="faheem-contribution.pdf") != "sent":
        return False
    with transaction.atomic():
        if not execute("""
            UPDATE faheem_mvp.contributions SET previewed_by=%s,preview_digest=%s,previewed_at=now()
            WHERE id=%s AND state='submitted'
        """, (actor, checksum, entry)):
            return False
        audit("contribution_preview_sent", actor, entry)
    return True


def publish_contribution(entry, telegram, drive):
    item = one("SELECT * FROM faheem_mvp.contributions WHERE id=%s AND state='approved'", (entry,))
    if not item or not (scanned := _scanned_contribution(item, telegram)):
        return False
    body, checksum = scanned
    if item["preview_digest"] and item["preview_digest"] != checksum:
        with transaction.atomic():
            if execute("""
                UPDATE faheem_mvp.contributions SET state='submitted',reviewed_by=NULL,review_ref=NULL,
                    preview_digest=NULL,previewed_by=NULL,previewed_at=NULL WHERE id=%s AND state='approved'
            """, (entry,)):
                audit("contribution_preview_digest_changed", None, entry)
        return False
    copy = drive.stage_copy(entry, body)
    with transaction.atomic():
        if not one("SELECT id FROM faheem_mvp.contributions WHERE id=%s AND state='approved' FOR UPDATE", (entry,)):
            return False
        author = one("SELECT display_name FROM faheem_mvp.student_accounts WHERE id=%s", (item["account_id"],))
        attribution = (f"مساهمة: {author['display_name']}"
                       if item.get("attribution_consent") and author and author["display_name"]
                       else "مساهمة طلابية")
        material = insert("educational_materials", {"id": uuid4(), "course_id": item["course_id"], "provider_id": copy,
            "source_class": "contribution", "category": item["category"], "title": item["title"],
            "academic_year_id": item["academic_year_id"],
            "search_title": arabic_key(item["title"]), "rights_ref": item["rights_ref"],
            "attribution": attribution, "digest": checksum, "byte_size": len(body)}, returning="id")
        execute("UPDATE faheem_mvp.contributions SET state='published',material_id=%s WHERE id=%s", (material, entry))
        audit("contribution_published", None, material, item["rights_ref"])
    return True


@transaction.atomic
def manage_guide_source(actor, material, scope, evidence, *, section=None):
    from .admin_access import allows

    require(allows(actor, "content") and config("guide_generation"), 403)
    if section is None:
        require(execute("""
            DELETE FROM faheem_mvp.guide_assessment_sources WHERE assessment_scope_id=%s AND material_id=%s
        """, (scope, material)), 404)
        execute("""
            UPDATE faheem_mvp.guide_requests SET state='source_only',result=NULL,plan=NULL
            WHERE assessment_scope_id=%s AND source_ids @> %s
        """, (scope, json_value([str(material)])))
        audit("guide_assessment_source_revoked", actor, f"{scope}/{material}", evidence)
        return
    require(3 <= len(section) <= 150 and section.isprintable(), 422)
    source = one(f"""
        SELECT m.id FROM faheem_mvp.educational_materials m JOIN faheem_mvp.publication_scopes s ON s.course_id=m.course_id
        WHERE s.id=%s AND m.id=%s AND m.ai_approved_at IS NOT NULL AND m.archived_at IS NULL AND {_ELIGIBLE}
          AND (m.academic_year_id IS NULL OR m.academic_year_id=s.academic_year_id)
    """, (scope, material))
    require(source, 404)
    require(insert("guide_assessment_sources", {"assessment_scope_id": scope, "material_id": material,
        "syllabus_section": section, "approved_by": actor, "evidence_ref": evidence}, ignore=True), 409)
    audit("guide_assessment_source_approved", actor, f"{scope}/{material}", evidence)


def guide_assessments(course):
    require(config("content_reads"), 503)
    return query(f"""
        SELECT DISTINCT s.id AS scope_id,y.label AS academic_year,e.label AS session,y.start_year,e.official_order
        FROM faheem_mvp.guide_assessment_sources a JOIN faheem_mvp.educational_materials m ON m.id=a.material_id
        JOIN faheem_mvp.publication_scopes s ON s.id=a.assessment_scope_id
        JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
        JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id
        WHERE s.course_id=%s AND m.archived_at IS NULL AND {_ELIGIBLE}
        ORDER BY y.start_year DESC,e.official_order DESC,s.id LIMIT 30
    """, (course,))


def _sources(course, ids=None, approved=True, *, scope=None):
    eligible = " AND m.ai_approved_at IS NOT NULL AND length(m.excerpt)<=4000" if approved else ""
    restricted = " AND m.id=ANY(%s::uuid[])" if ids is not None else ""
    return query(f"""
        SELECT m.id,m.title,m.digest,m.excerpt,a.syllabus_section FROM faheem_mvp.educational_materials m
        LEFT JOIN faheem_mvp.guide_assessment_sources a ON a.material_id=m.id AND a.assessment_scope_id=%s
        WHERE m.course_id=%s AND (%s::bigint IS NULL OR a.material_id IS NOT NULL)
          AND m.archived_at IS NULL AND {_ELIGIBLE}{eligible}{restricted}
        ORDER BY m.published_at DESC,m.id LIMIT 8
    """, (scope, course, scope, ids) if ids is not None else (scope, course, scope))


@transaction.atomic
def request_guide(account, course, topic, *, scope=None, minutes=None):
    require(config("content_reads"), 503)
    require(one("SELECT id FROM faheem_mvp.courses WHERE id=%s", (course,)), 422)
    require(minutes is None or 10 <= minutes <= 180, 422)
    if scope is not None:
        require(one("SELECT 1 FROM faheem_mvp.publication_scopes WHERE id=%s AND course_id=%s", (scope, course)),
                422, "GUIDE_ASSESSMENT_MISMATCH")
    require(3 <= len(topic) <= 100 and all(char.isalnum() or char in " .()-"
            or unicodedata.category(char) == "Mn" for char in topic)
            and not re.search(r"[0-9]{6,}", digits(topic)), 422)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    count = one("""
        SELECT count(*) AS count FROM faheem_mvp.guide_requests WHERE account_id=%s AND requested_at>=now()-interval '1 day'
    """, (account,))["count"]
    require(count < 5, 429)
    refs = [source["id"] for source in _sources(course, scope=scope)]
    request = {"id": uuid4(), "account_id": account, "course_id": course, "topic": topic,
               "source_ids": json_value(refs), "assessment_scope_id": scope, "review_minutes": minutes}
    approval = config("guide_model_approval")
    if approval and refs and config("guide_generation"):
        execute("SELECT pg_advisory_xact_lock(704842, 3)")
        used = one("""
            SELECT count(*) AS count FROM faheem_mvp.guide_requests
            WHERE generation_approval IS NOT NULL AND requested_at>=now()-interval '1 day'
        """)["count"]
        if used >= config("guide_daily_budget"):
            return insert("guide_requests", {**request, "state": "source_only",
                "failure_code": "GENERATION_BUDGET_EXHAUSTED"}, returning="id")
    return insert("guide_requests", {**request, "generation_approval": approval or None,
        "state": "queued" if refs and config("guide_generation") else "source_only"}, returning="id")


def _uncovered_topics(topic, quotes, sources, scope):
    covered_text = " ".join(item.get("quote", "") for item in (quotes or ()))
    covered_words = {w for w in arabic_key(covered_text).split() if len(w) >= 3}
    missing = []
    if scope is not None:
        for src in sources:
            section = (src.get("syllabus_section") or "").strip()
            if section:
                sec_words = {w for w in arabic_key(section).split() if len(w) >= 3}
                if sec_words and not (sec_words & covered_words):
                    missing.append(section)
    for word in arabic_key(topic).split():
        if len(word) >= 3 and word not in covered_words and word not in missing:
            missing.append(word)
    return list(dict.fromkeys(missing))


def guide_detail(account, guide):
    require(config("content_reads"), 503)
    job = one("SELECT * FROM faheem_mvp.guide_requests WHERE id=%s AND account_id=%s", (guide, account))
    require(job, 404)
    refs = job["source_ids"]
    scope = job["assessment_scope_id"]
    approved = _sources(job["course_id"], refs, scope=scope)
    valid = len(approved) == len(refs)
    if job["state"] == "queued":
        valid = valid and (job["dispatched_at"] or job["requested_at"]) > now() - _GUIDE_STAGE_LIMIT
    if job["generation_approval"]:
        valid = valid and job["generation_approval"] == config("guide_model_approval") and (
            job["state"] != "ready" or job["model_version"] == config("guide_model_version"))
    ready = valid and job["state"] == "ready"
    sources = approved if ready else _sources(job["course_id"], approved=False, scope=scope)
    result = {"id": job["id"], "state": job["state"] if valid else "source_only", "guide": job["result"] if ready else None,
              "sources": [{"id": row["id"], "title": row["title"], "revision": row["digest"]} for row in sources]}
    if ready:
        missing = _uncovered_topics(job["topic"], job["result"], approved, scope)
        result["generated_at"] = job["completed_at"]
        result["model_version"] = job["model_version"]
        result["missing_topics"] = missing
        result["uncertainty"] = (
            "بعض محاور المراجعة المطلوبة لا تتوفر لها تغطية كافية في المصادر المعتمدة."
            if missing
            else "الدليل استرشادي ومقيّد بالمقتطفات المعتمدة؛ راجع المصادر عند التحقق."
        )
    if scope is not None:
        result["assessment"] = one("""
            SELECT s.id AS scope_id,y.label AS academic_year,e.label AS session FROM faheem_mvp.publication_scopes s
            JOIN faheem_mvp.academic_years y ON y.id=s.academic_year_id
            JOIN faheem_mvp.exam_sessions e ON e.id=s.exam_session_id WHERE s.id=%s
        """, (scope,))
        for item, source in zip(result["sources"], sources):
            item["syllabus_section"] = source["syllabus_section"]
    if ready and job["plan"]:
        total = job["review_minutes"] or max(10, len(job["plan"]) * 5)
        duration, remainder = divmod(total, len(job["plan"]))
        result["plan"] = {"type": "generated", "review_minutes": total, "steps": [
            {"instruction": _STUDY_ACTIONS[step["action"]], "citation": job["result"][step["evidence"]],
             "minutes": duration + int(index < remainder)}
            for index, step in enumerate(job["plan"])
        ]}
    elif ready:
        result["plan"] = {
            "type": "extractive", "review_minutes": job["review_minutes"] or min(30, 5 + 3 * len(job["result"])),
            "steps": ["اقرأ المقتطفات مع الرجوع إلى سياقها في المصدر.",
                      "لخّص الفكرة الأساسية لكل مقتطف بكلماتك.",
                      "استخدم أمثلة المصدر لاختبار فهمك قبل المراجعة التالية."],
        }
    return result


@transaction.atomic
def refresh_guide(account, guide):
    require(config("content_reads"), 503)
    job = one("SELECT * FROM faheem_mvp.guide_requests WHERE id=%s AND account_id=%s FOR UPDATE", (guide, account))
    require(job, 404)
    return request_guide(account, job["course_id"], job["topic"], scope=job["assessment_scope_id"],
                         minutes=job["review_minutes"])


def expire_guides(guide=None):
    execute("""
        UPDATE faheem_mvp.guide_requests
        SET state='source_only',completed_at=statement_timestamp(),
            failure_code=CASE WHEN dispatched_at IS NULL THEN 'GUIDE_QUEUE_EXPIRED' ELSE 'GUIDE_DISPATCH_EXPIRED' END
        WHERE state='queued' AND COALESCE(dispatched_at,requested_at)<=statement_timestamp()-%s
          AND (%s::uuid IS NULL OR id=%s)
    """, (_GUIDE_STAGE_LIMIT, guide, guide))


def _verified_guide(data, records, expected_model=None):
    if not isinstance(data, dict):
        return None
    version, items = data.get("model_version"), data.get("items")
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", version) or not isinstance(items, list) or not 1 <= len(items) <= 8:
        return None
    records = {record["id"]: record for record in records}
    result = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("source_id"), str) or not isinstance(item.get("quote"), str):
            return None
        source, quote = records.get(item["source_id"]), item["quote"]
        if not source or item.get("digest") != source["digest"] or not 6 <= len(quote.encode()) <= 1000 or quote not in source["excerpt"]:
            return None
        result.append({"source_id": source["id"], "revision": source["digest"], "quote": quote})
    plan = None
    if expected_model:
        plan = data.get("steps")
        if version != expected_model or not isinstance(plan, list) or not 1 <= len(plan) <= 6:
            return None
        used = set()
        for step in plan:
            if not isinstance(step, dict) or set(step) != {"action", "evidence"}:
                return None
            action, index = step["action"], step["evidence"]
            if (not isinstance(action, str) or action not in _STUDY_ACTIONS or type(index) is not int
                    or not 0 <= index < len(result) or (action, index) in used):
                return None
            used.add((action, index))
    return version, result, plan


def process_guide(guide):
    if recovery_held():
        return
    token = uuid4()
    job = one("""
        UPDATE faheem_mvp.guide_requests SET dispatched_at=statement_timestamp(),dispatch_token=%s
        WHERE id=%s AND state='queued' AND dispatch_token IS NULL
          AND requested_at>statement_timestamp()-%s RETURNING *
    """, (token, guide, _GUIDE_STAGE_LIMIT))
    if not job:
        return
    refs = job["source_ids"]
    scope = job["assessment_scope_id"]
    records = _sources(job["course_id"], refs, scope=scope)
    result = None
    started = monotonic()
    approval = job["generation_approval"]
    model = config("guide_model_version") if approval and approval == config("guide_model_approval") else None
    version = "2.0" if approval else "1.0"
    if config("guide_generation") and config("guide_token") and len(refs) == len(records) and (not approval or model):
        try:
            payload = {"version": version, "topic": arabic_key(job["topic"]),
                       "sources": [{key: record[key] for key in ("id", "digest", "excerpt")} for record in records]}
            if model:
                payload.update(approval=approval, model_version=model)
            response = request_json(config("guide_url"), "/v1/guide", config("guide_token"),
                                    payload, timeout=httpx.Timeout(12, connect=3))
            result = _verified_guide(response.json(), records, model) if response.is_success else None
        except (httpx.HTTPError, ValueError):
            pass
    with transaction.atomic():
        active = one("""
            SELECT dispatched_at FROM faheem_mvp.guide_requests WHERE id=%s AND state='queued' AND dispatch_token=%s FOR UPDATE
        """, (guide, token))
        if not active:
            return
        if active["dispatched_at"] <= now() - _GUIDE_STAGE_LIMIT:
            expire_guides(guide)
            return
        if result and len(_sources(job["course_id"], refs, scope=scope)) == len(refs):
            execute("UPDATE faheem_mvp.guide_requests SET state='ready',result=%s,model_version=%s,plan=%s WHERE id=%s",
                    (json_value(result[1]), result[0], json_value(result[2]) if result[2] else None, guide))
        else:
            execute("UPDATE faheem_mvp.guide_requests SET state='source_only',result=NULL WHERE id=%s", (guide,))
        fingerprint = digest(encoded([version, approval, model, job["course_id"], scope, job["review_minutes"], digest(job["topic"]),
                                      [(record["id"], record["digest"], digest(record["excerpt"]), record["syllabus_section"])
                                       for record in records]]))
        execute("""
            UPDATE faheem_mvp.guide_requests SET completed_at=now(),input_fingerprint=%s,elapsed_ms=%s,contract_version=%s,
                failure_code=CASE WHEN state='source_only' THEN 'SOURCE_OR_GENERATION_UNAVAILABLE' END WHERE id=%s
        """, (fingerprint, round((monotonic() - started) * 1000), version, guide))
