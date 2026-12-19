import subprocess
from itertools import groupby

from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import path
from django.utils.timezone import now
from django.views.decorators.http import require_GET
from rest_framework.serializers import ChoiceField, IntegerField, RegexField

from . import academic, content, identity, publication, reports
from .api_urls import library_filters, record_filters, resource_filters, resource_page_url
from .http import available, checked_params, integer, text, web
from .support import Rejected, config, digest, encoded, is_policy_approved, one, query, require


def _student(request):
    return identity.authenticate(request.session.get("student_token"))


def _page(request, template, context=None, status=200):
    return render(request, f"mvp/{template}.html", {**(context or {}),
        "can_register": bool(config("phone_verifier_approval")),
        "can_claim": config("academic_claims"), "can_browse": config("content_reads"),
        "can_rank": academic.ranking_enabled(),
        "can_search_candidates": bool(identity.claim_candidate_mode()),
        "exact_id_required": identity.claim_candidate_mode() == "exact_id_only",
        "can_write_tips": bool(config("contribution_policy")),
        "can_search_records": config("academic_reads")}, status=status)


@require_GET
def up(request):
    return HttpResponse("OK", content_type="text/plain")


@web(["GET"], database=False)
def home(request, invalid_login=False):
    account = None
    if available() and request.session.get("student_token"):
        try:
            account = _student(request)
        except Rejected as error:
            if error.status != 401:
                raise
            request.session.pop("student_token", None)
    profile = identity.profile(account) if account is not None else None
    results = None
    selected_filters = {}
    if account and config("academic_reads"):
        filters = checked_params(request.GET, page=integer(required=False),
                                 course_id=integer(required=False), academic_year_id=integer(required=False))
        selected_filters = {
            "course_id": filters.get("course_id"),
            "academic_year_id": filters.get("academic_year_id"),
        }
        results = academic.student_results_page(
            account, course=selected_filters["course_id"], year=selected_filters["academic_year_id"],
            page=filters.get("page", 1),
        )
    periods = [(year, list(rows)) for year, rows in groupby(results["attempts"], lambda row: row["academic_year"])] if results else []
    courses = query("SELECT id,name FROM faheem_mvp.courses ORDER BY name,id") if account and config("academic_reads") else []
    years = query("SELECT id,label FROM faheem_mvp.academic_years ORDER BY start_year DESC") if account and config("academic_reads") else []
    return _page(request, "student", {"profile": profile, "academic": results, "periods": periods,
        "result_filters": selected_filters, "result_courses": courses, "result_years": years,
        "telegram_code": request.session.pop("telegram_code", None), "claim_requested": request.session.pop("claim_requested", False),
        "telegram_bound": bool(profile and identity.bound_telegram(account)), "invalid_login": invalid_login},
        status=401 if invalid_login else 200)


def _set_session(request, token):
    request.session.cycle_key()
    request.session["student_token"] = token
    return redirect("student_home")


@web(["POST"], "web-auth", 8)
def login(request):
    try:
        data = checked_params(request.POST, phone=text(15), password=text(72, trim_whitespace=False))
        token = identity.login(**data)
    except Rejected as error:
        if error.status not in {401, 422}:
            raise
        return _page(request, "student", {"invalid_login": True}, status=error.status)
    return _set_session(request, token)


@web(["POST"])
def logout(request):
    identity.logout(request.session.get("student_token"))
    request.session.flush()
    return redirect("student_home")


@web(["POST"], "web-auth", 8)
def change_password(request):
    data = checked_params(request.POST, current=text(72, trim_whitespace=False), password=text(72, trim_whitespace=False))
    identity.change_password(_student(request), data["current"], data["password"])
    request.session.flush()
    return redirect("student_home")


@web(["GET", "POST"], "record-search", 15)
def record_search(request):
    account = _student(request)
    require(config("academic_reads"), 503)
    result = None
    directory = request.POST.get("scope") == "directory"
    if request.method == "POST":
        result = academic.record_search(account, directory=directory, **record_filters(request.POST))
    return _page(request, "record_search", {"result": result, "filters": request.POST, "directory": directory,
        "directory_available": is_policy_approved(config("record_directory_approval")),
        "years": query("SELECT id,label FROM faheem_mvp.academic_years ORDER BY start_year DESC"),
        "courses": query("SELECT id,name FROM faheem_mvp.courses ORDER BY name,id")})


@web(["POST"], "web-auth", 8)
def telegram_code(request):
    request.session["telegram_code"] = identity.challenge("bind", _student(request))
    return redirect("student_home")


@web(["POST"], "web-auth", 8)
def telegram_unbind(request):
    account = _student(request)
    identity.unbind_telegram(account, checked_params(request.POST, password=text(72, trim_whitespace=False))["password"])
    request.session.pop("telegram_code", None)
    return redirect("student_home")


@web(["POST"], "web-auth", 8)
def claim(request):
    data = checked_params(request.POST, code=text(64, min_length=64, trim_whitespace=False))
    identity.request_claim(_student(request), data["code"])
    request.session["claim_requested"] = True
    return redirect("student_home")


@web(["GET", "POST"], "web-claim", 8)
def claim_candidates(request):
    account = _student(request)
    claim_status = identity.claim_status(account)
    if request.method == "GET":
        return _page(request, "claims", {"claim_status": claim_status})
    action = request.POST.get("action")
    if action == "find":
        data = checked_params(request.POST, year=IntegerField(min_value=1900, max_value=2200),
                              university_id=text(64, required=False, allow_blank=True))
        university_id = data.get("university_id") or ""
        options = identity.claim_candidates(account, data["year"], university_id or None)
        return _page(request, "claims", {
            "options": options, "searched": True, "claim_status": claim_status,
            "year": data["year"], "university_id": university_id,
            "candidate_limit": options.limit, "candidates_truncated": options.truncated,
        })
    if action == "provisional":
        identity.provisional_record(account, identity.profile(account)["display_name"])
    else:
        require(action == "select", 422)
        identity.select_candidate(account, checked_params(request.POST, candidate=text(64, min_length=64))["candidate"])
        request.session["claim_requested"] = True
    return redirect("student_home")


@web(["GET", "POST"], "web-auth", 8, database=False)
def recovery(request):
    if request.method == "POST":
        require(available(), 503)
        identity.queue_recovery(checked_params(request.POST, phone=text(15))["phone"])
        request.session["recovery_requested"] = True
        return redirect("student_recovery")
    return _page(request, "recovery", {
        "requested": request.session.pop("recovery_requested", False),
        "lost_chat_enabled": identity.lost_chat_recovery_enabled(),
        "lost_chat_pending": request.session.get("lost_chat_recovery"),
    })


@web(["POST"], "web-auth", 8)
def reset_password(request):
    identity.reset_password(**checked_params(request.POST, token=text(64, min_length=64, trim_whitespace=False),
                                             password=text(72, trim_whitespace=False)))
    request.session.flush()
    return redirect("student_home")


@web(["POST"], "web-auth", 8)
def lost_chat_challenge(request):
    phone = identity.phone_number(checked_params(request.POST, phone=text(15))["phone"])
    request.session["lost_chat_recovery"] = {"phone": phone, "challenge": identity.begin_lost_chat_recovery(phone)}
    return redirect("student_recovery")


@web(["POST"], "web-auth", 8)
def lost_chat_reset(request):
    pending = request.session.get("lost_chat_recovery")
    require(pending, 422)
    data = checked_params(request.POST, proof=text(150, trim_whitespace=False), password=text(72, trim_whitespace=False))
    identity.complete_lost_chat_recovery(pending["phone"], pending["challenge"], data["proof"], data["password"])
    request.session.flush()
    return redirect("student_home")


@web(["GET", "POST"], "web-auth", 8)
def register(request):
    require(config("phone_verifier_approval"), 503)
    pending = request.session.get("registration")
    if request.method == "GET":
        return _page(request, "registration", {"pending": pending})
    require(pending, 422)
    if request.POST.get("action") == "find_candidates":
        data = checked_params(
            request.POST,
            name=text(150),
            year=IntegerField(min_value=1900, max_value=2200),
            university_id=text(64, required=False, allow_blank=True),
            proof=text(150, required=False, allow_blank=True, trim_whitespace=False),
        )
        options = identity.preactivation_candidates(
            pending["challenge"], data["name"], data["year"], data.get("university_id") or None,
            phone=pending["phone"], proof=data.get("proof") or None,
        )
        pending = {**pending, "name": data["name"], "verified": True}
        request.session["registration"] = pending
        return _page(request, "registration", {
            "pending": pending, "options": options, "searched": True,
            "year": data["year"], "university_id": data.get("university_id", ""),
            "candidate_limit": options.limit, "candidates_truncated": options.truncated,
        })
    data = checked_params(
        request.POST,
        name=text(150),
        password=text(72, trim_whitespace=False),
        proof=text(150, required=False, allow_blank=True, trim_whitespace=False),
        record_mode=ChoiceField(choices=["provisional", "candidate"], required=False, allow_blank=True),
        default_mode=ChoiceField(choices=["provisional"], required=False, allow_blank=True),
        candidate=RegexField(r"\A[a-f0-9]{64}\Z", required=False, allow_blank=True, trim_whitespace=False),
    )
    selected = data.get("candidate") or None
    mode = "candidate" if selected and not data.get("record_mode") else (data.get("record_mode") or data.get("default_mode") or None)
    token = identity.register(
        pending["phone"], data["name"], data["password"], pending["challenge"],
        data.get("proof") or None,
        record_mode=mode,
        candidate=selected,
    )
    request.session.pop("registration", None)
    return _set_session(request, token)


@web(["POST"], "web-auth", 8)
def register_challenge(request):
    phone = identity.phone_number(checked_params(request.POST, phone=text(15))["phone"])
    request.session["registration"] = {"phone": phone, "challenge": identity.begin_registration(phone)}
    return redirect("student_register")


@web(["GET", "POST"], "web-auth", 8)
def telegram_register(request):
    require(config("phone_verifier_approval"), 503)
    if request.method == "GET":
        return _page(request, "registration", {"telegram_onboarding": True})
    if request.POST.get("action") == "find_candidates":
        data = checked_params(
            request.POST,
            token=text(64, min_length=64, trim_whitespace=False),
            name=text(150),
            year=IntegerField(min_value=1900, max_value=2200),
            university_id=text(64, required=False, allow_blank=True),
        )
        options = identity.preactivation_candidates(
            data["token"], data["name"], data["year"], data.get("university_id") or None,
            telegram_onboarding=True,
        )
        return _page(request, "registration", {
            "telegram_onboarding": True, "options": options, "searched": True,
            "token": data["token"], "name": data["name"], "year": data["year"],
            "university_id": data.get("university_id", ""),
            "candidate_limit": options.limit, "candidates_truncated": options.truncated,
        })
    data = checked_params(
        request.POST,
        token=text(64, min_length=64, trim_whitespace=False),
        name=text(150),
        password=text(72, trim_whitespace=False),
        record_mode=ChoiceField(choices=["provisional", "candidate"], required=False, allow_blank=True),
        default_mode=ChoiceField(choices=["provisional"], required=False, allow_blank=True),
        candidate=RegexField(r"\A[a-f0-9]{64}\Z", required=False, allow_blank=True, trim_whitespace=False),
    )
    selected = data.get("candidate") or None
    mode = "candidate" if selected and not data.get("record_mode") else (data.get("record_mode") or data.get("default_mode") or None)
    return _set_session(request, identity.finish_telegram_registration(
        data["token"], data["name"], data["password"],
        record_mode=mode,
        candidate=selected,
    ))


@web(["GET"])
def library(request):
    _student(request)
    filters = library_filters(request.GET)
    data = content.catalogue(**filters)
    params = request.GET.copy()
    page = data["current_page"]
    previous_url = next_url = ""
    if page > 1:
        params["page"] = page - 1
        previous_url = "?" + params.urlencode()
    if page < data["last_page"]:
        params["page"] = page + 1
        next_url = "?" + params.urlencode()
    navigation = content.library_navigation(**{key: value for key, value in filters.items() if key not in {"page", "search"}})

    def browse_url(**branch):
        params = request.GET.copy()
        params.pop("page", None)
        params.pop("q", None)
        for key, value in branch.items():
            if value is None:
                params.pop(key, None)
            else:
                params[key] = value
        return request.path + ("?" + params.urlencode() if params else "")

    for year in navigation["study_years"]:
        year["url"] = browse_url(study_year=year["id"], course_id=None, academic_year_id=None)
        year["count"] = navigation["branch_counts"]["study_years"].get(str(year["id"]), 0)
    for course in navigation["courses"]:
        course["url"] = browse_url(study_year=course["study_year"], course_id=course["id"], academic_year_id=None)
        course["count"] = navigation["branch_counts"]["courses"].get(str(course["id"]), 0)
    for year in navigation["academic_years"]:
        year["url"] = browse_url(academic_year_id=year["id"])
        year["count"] = navigation["branch_counts"]["academic_years"].get(str(year["id"]), 0)
    for material in data["data"]:
        material["type_label"] = content.MATERIAL_TYPES[material["category"]]
        material["source_label"] = content.SOURCE_CLASSES.get(material["source_class"], material["attribution"])
    return _page(request, "library", {"items": data["data"], "previous_url": previous_url,
        "next_url": next_url, "search": request.GET.get("q", ""), "filters": filters, "study_years": range(1, 6),
        "navigation": navigation, "material_types": content.MATERIAL_TYPES,
        "all_years_url": browse_url(study_year=None, course_id=None, academic_year_id=None),
        "all_calendar_url": browse_url(academic_year_id=None), "reported": request.session.pop("material_reported", False)})


@web(["GET"])
def rankings(request):
    _student(request)
    data = checked_params(request.GET, scope=ChoiceField(choices=["overall", "study_year", "department", "course"], required=False),
        key=text(40, required=False, allow_blank=True), publication_scope=integer(required=False), study_year=integer(5, required=False),
        academic_year=IntegerField(min_value=1900, max_value=2200, required=False),
        department=RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z", required=False, allow_blank=True))
    scope, key = data.get("scope", "overall"), data.get("key", "")
    choices = academic.ranking_choices(scope)
    if not key and scope == "course" and data.get("publication_scope"):
        key = str(data["publication_scope"])
    if not key and scope in {"study_year", "department"} and data.get("study_year"):
        if scope == "study_year" or data.get("department"):
            parts = [data.get("department") if scope == "department" else None, data["study_year"], data.get("academic_year")]
            key = "/".join(str(part) for part in parts if part is not None)
    board = academic.ranking_board(scope, key) if scope == "overall" or key else None
    selected = dict(data)
    if board:
        selected["study_year"] = board["context"].get("study_year")
        selected["academic_year"] = board["context"].get("academic_start_year")
        if scope == "course":
            selected["publication_scope"] = int(board["key"])
        if scope == "department":
            selected["department"] = board["key"].split("/", 1)[0]
    return _page(request, "rankings", {"board": board, "scope": scope, "choices": choices, "selected": selected})


def _pdf(raw, filename, inline=False):
    disposition = "inline" if inline else "attachment"
    return HttpResponse(raw, content_type="application/pdf", headers={
        "Content-Disposition": f'{disposition}; filename="{filename}"', "X-Content-Type-Options": "nosniff",
    })


@web(["GET"], "library-download", 30)
def download(request, material):
    _student(request)
    return _pdf(content.download_material(material), "faheem-resource.pdf", inline=request.GET.get("preview") == "1")


@web(["GET"], "marks-source-download", 30)
def marks_source(request, scope):
    return _pdf(publication.download_marks_source(_student(request), scope), f"faheem-marks-{scope}.pdf",
                inline=request.GET.get("preview") == "1")


def report_data(account, scope=None):
    data = academic.student_results(account)
    require(data["record"] and data["record"]["provenance"] == "faculty", 404)
    if scope is not None:
        data["attempts"] = [row for row in data["attempts"] if row["scope_id"] == scope]
    require(data["attempts"], 404)
    return data


def report_html(data, *, single=False):
    return render_to_string("mvp/report.html", {
        "report": data,
        "single": single,
        "labels": reports.report_labels(),
        "generated_at": now(),
    })


def render_pdf(html):
    renderer = config("pdf_renderer")
    require(renderer, 503, "REPORT_RENDERER_UNCONFIGURED")
    try:
        process = subprocess.run([renderer, "-", "-"], input=html.encode("utf-8"), capture_output=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        require(False, 503, "REPORT_RENDERER_UNAVAILABLE")
    require(process.stdout.startswith(b"%PDF-"), 503)
    return process.stdout


@web(["GET"], "report", 15)
def report(request, scope=None):
    account = _student(request)
    data = report_data(account, scope)
    if request.GET.get("pdf") not in ("1", "true", "yes", "on"):
        telegram_delivery = bool(config("pdf_renderer") and config("telegram_token") and identity.bound_telegram(account))
        return HttpResponse(render_to_string("mvp/report.html", {
            "report": data,
            "single": scope is not None,
            "labels": reports.report_labels(),
            "generated_at": now(),
            "telegram_delivery": telegram_delivery,
            "scope": scope,
            "marks_source_available": bool(publication.marks_source_policy()),
            "csrf_token": get_token(request),
        }))
    pdf = render_pdf(report_html(data, single=scope is not None))
    require(digest(encoded(data)) == digest(encoded(report_data(account, scope))), 409)
    return _pdf(pdf, "faheem-results.pdf")


@web(["POST"], "report", 15)
def request_telegram_report(request, scope=None):
    return redirect("student_report_status", report_id=reports.request_report(_student(request), scope))


@web(["GET"], "report", 30)
def report_status(request, report_id):
    return _page(request, "report_status", {"report": reports.report_status(_student(request), report_id)})


@web(["POST"], "material-report", 8)
def report_material(request, material):
    reasons = ["rights", "incorrect", "privacy", "other"]
    reason = checked_params(request.POST, reason=ChoiceField(choices=reasons))["reason"]
    content.report_material(_student(request), str(material), reason)
    request.session["material_reported"] = True
    return redirect("student_library")


@web(["GET", "POST"], "study-tips", 8)
def my_tips(request):
    account = _student(request)
    require(config("contribution_policy"), 503)
    if request.method == "POST":
        data = checked_params(request.POST, course=IntegerField(min_value=1, max_value=2**63 - 1),
                              year=IntegerField(min_value=1900, max_value=2200, required=False), rights=text(150),
                              title=text(150), body=text(2000))
        content.create_tip(account, data["course"], data.get("year"), data["rights"], data["title"], data["body"])
        return redirect("student_my_tips")
    return _page(request, "my_tips", {"tips": content.owned_tips(account),
        "courses": query("SELECT id,name FROM faheem_mvp.courses ORDER BY name,id"),
        "years": query("SELECT label,start_year FROM faheem_mvp.academic_years ORDER BY start_year DESC")})


@web(["POST"], "study-tips", 8)
def change_tip(request, entry):
    account = _student(request)
    action = checked_params(request.POST, action=ChoiceField(choices=["edit", "submit"]))["action"]
    if action == "submit":
        content.submit_tip(account, str(entry))
    else:
        content.edit_tip(account, str(entry), **checked_params(request.POST, title=text(150), body=text(2000)))
    return redirect("student_my_tips")


@web(["GET"])
def zanqa(request, course):
    _student(request)
    filters = resource_filters(request.GET)
    catalogue = content.resources(course, academic_year=filters.get("academic_year_id"), search=filters.get("q", ""),
                                  page=filters.get("page", 1))
    for item in catalogue["items"]:
        item["zanqa_section_label"] = content.ZANQA_SECTIONS.get(item.get("zanqa_section"))
    selected = one("SELECT name FROM faheem_mvp.courses WHERE id=%s", (course,))
    require(selected, 404)
    return _page(request, "zanqa", {"items": catalogue["items"], "tips": content.published_tips(course),
        "course": course, "course_name": selected["name"], "assessments": content.guide_assessments(course), "resource_filters": filters,
        "academic_years": content.zanqa_years(course), "previous_url": resource_page_url(request, catalogue["previous"]),
        "next_url": resource_page_url(request, catalogue["next"])})


@web(["GET", "POST"], "software", 8)
def software(request):
    account = _student(request)
    if request.method == "POST":
        data = checked_params(
            request.POST,
            course_id=IntegerField(min_value=1, max_value=2**63 - 1),
            title=text(150),
            url=text(300),
            description=text(500, required=False, allow_blank=True),
            platform=text(100, required=False, allow_blank=True),
            version=text(100, required=False, allow_blank=True),
            requirements=text(500, required=False, allow_blank=True),
            setup_steps=text(3000),
            academic_year=IntegerField(min_value=1900, max_value=2200, required=False),
        )
        steps = [line.strip() for line in data["setup_steps"].splitlines() if line.strip()]
        content.submit_software_guide(
            account, data["course_id"], data["title"], data["url"], data.get("description", ""),
            platform=data.get("platform") or None, version=data.get("version") or None,
            requirements=data.get("requirements") or None, setup_steps=steps,
            academic_year=data.get("academic_year"),
        )
        request.session["software_submitted"] = True
        return redirect("student_software")
    filters = resource_filters(request.GET, software=True)
    catalogue = content.resources(filters.get("course_id"), "software", search=filters.get("q", ""), page=filters.get("page", 1))
    return _page(request, "software", {"items": catalogue["items"], "course_choices": content.software_courses(),
        "courses": query("SELECT id,name FROM faheem_mvp.courses ORDER BY name,id"),
        "submitted": request.session.pop("software_submitted", False),
        "resource_filters": filters, "previous_url": resource_page_url(request, catalogue["previous"]),
        "next_url": resource_page_url(request, catalogue["next"])})


@web(["GET"])
def contributions(request):
    account = _student(request)
    data = checked_params(request.GET, page=IntegerField(min_value=1, max_value=1000, required=False))
    history = content.contribution_history(account, data.get("page", 1))
    return _page(request, "contributions", {"history": history})


@web(["POST"], "web-guide", 8)
def request_guide(request, course):
    account = _student(request)
    data = checked_params(request.POST, topic=text(100), scope=IntegerField(min_value=1, max_value=2**63 - 1, required=False),
                          minutes=IntegerField(min_value=10, max_value=180, required=False))
    return redirect("student_guide", guide_id=content.request_guide(account, course, **data))


@web(["GET"])
def guide(request, guide_id):
    return _page(request, "guide", {"guide": content.guide_detail(_student(request), guide_id)})


@web(["POST"], "web-guide", 8)
def refresh_guide(request, guide_id):
    return redirect("student_guide", guide_id=content.refresh_guide(_student(request), guide_id))


urlpatterns = [
    path("up", up),
    path("", home, name="student_home"),
    path("login", login, name="student_login"),
    path("logout", logout, name="student_logout"),
    path("account/password", change_password, name="student_password"),
    path("record-search", record_search, name="student_record_search"),
    path("study-tips", my_tips, name="student_my_tips"),
    path("study-tips/<uuid:entry>", change_tip, name="student_change_tip"),
    path("contributions", contributions, name="student_contributions"),
    path("telegram-code", telegram_code, name="student_telegram_code"),
    path("telegram-unbind", telegram_unbind, name="student_telegram_unbind"),
    path("academic-claim", claim, name="student_claim"),
    path("academic-claim/candidates", claim_candidates, name="student_claim_candidates"),
    path("account/recovery", recovery, name="student_recovery"),
    path("account/recovery/reset", reset_password, name="student_reset"),
    path("account/recovery/lost-chat/challenge", lost_chat_challenge, name="student_lost_chat_challenge"),
    path("account/recovery/lost-chat", lost_chat_reset, name="student_lost_chat_reset"),
    path("account/register", register, name="student_register"),
    path("account/register/challenge", register_challenge, name="student_register_challenge"),
    path("account/telegram/register", telegram_register, name="student_telegram_register"),
    path("library", library, name="student_library"),
    path("library/software", software, name="student_software"),
    path("rankings", rankings, name="student_rankings"),
    path("library/<uuid:material>", download, name="student_download"),
    path("library/<uuid:material>/report", report_material, name="student_material_report"),
    path("report", report, name="student_report"),
    path("report/<int:scope>", report, name="student_scope_report"),
    path("results/<int:scope>/source", marks_source, name="student_marks_source"),
    path("report/telegram", request_telegram_report, name="student_request_telegram_report"),
    path("report/<int:scope>/telegram", request_telegram_report, name="student_request_scope_telegram_report"),
    path("report/telegram/<uuid:report_id>", report_status, name="student_report_status"),
    path("zanqa/<int:course>", zanqa, name="student_zanqa"),
    path("zanqa/<int:course>/guide", request_guide, name="student_request_guide"),
    path("guide/<uuid:guide_id>", guide, name="student_guide"),
    path("guide/<uuid:guide_id>/refresh", refresh_guide, name="student_guide_refresh"),
]
