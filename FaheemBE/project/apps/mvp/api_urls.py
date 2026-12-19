import hmac
from contextlib import contextmanager

from django.http import HttpResponse, JsonResponse
from django.urls import path
from rest_framework import serializers as s

from . import academic, content, identity, publication, reports, telegram
from .http import api, checked_params, integer, json_body, text
from .support import Rejected, config, one, require


def _bearer_token(request):
    header = request.headers.get("Authorization", "")
    kind, _, token = header.partition(" ")
    return token if kind.lower() == "bearer" else ""


def _account(request):
    return identity.authenticate(_bearer_token(request))


@contextmanager
def _student_read(request):
    token = _bearer_token(request)
    try:
        yield token
    except Rejected as error:
        if error.status in (422, 503):
            # Authenticate before returning validation and feature errors, as on other student routes.
            identity.authenticate(token)
        raise


def _phone_input(request, **extra):
    return checked_params(json_body(request), phone=text(15), **extra)


def _secret():
    return text(72, trim_whitespace=False)


def _token(**kwargs):
    return s.RegexField(r"\A[a-f0-9]{64}\Z", trim_whitespace=False, **kwargs)


def _status(data, status):
    return JsonResponse(data, status=status)


@api("GET", maximum=None)
def ready(request):
    require(one("SELECT to_regclass('faheem_mvp.mvp_rate_limits') AS found")["found"], 503, "MIGRATIONS_REQUIRED")
    return {"status": "ready"}


@api("POST", "telegram", 180)
def webhook(request):
    secret = config("telegram_secret")
    require(secret and hmac.compare_digest(secret.encode(), request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token", "").encode()), 403)
    telegram.accept_update(json_body(request))
    return HttpResponse(status=204)


@api("POST", "auth", 8)
def registration_challenge(request):
    phone = _phone_input(request)["phone"]
    return _status({"challenge": identity.begin_registration(phone)}, 202)


@api("POST", "auth", 8)
def registration_candidates(request):
    data = _phone_input(
        request,
        challenge=_token(),
        name=text(150),
        year=s.IntegerField(min_value=1900, max_value=2200),
        university_id=text(64, required=False, allow_blank=True),
        proof=text(150, required=False, allow_blank=True, trim_whitespace=False),
    )
    candidates = identity.preactivation_candidates(
        data["challenge"], data["name"], data["year"], data.get("university_id") or None,
        phone=data["phone"], proof=data.get("proof") or None,
    )
    return {"candidates": candidates, "limit": candidates.limit, "truncated": candidates.truncated}


@api("POST", "auth", 8)
def register(request):
    data = _phone_input(
        request,
        name=text(150),
        password=_secret(),
        challenge=_token(),
        proof=text(150, required=False, allow_blank=True, trim_whitespace=False),
        record_mode=s.ChoiceField(choices=["provisional", "candidate"], required=False, allow_blank=True),
        candidate=_token(required=False, allow_blank=True),
    )
    return _status({"token": identity.register(
        data["phone"], data["name"], data["password"], data["challenge"],
        data.get("proof") or None,
        record_mode=data.get("record_mode") or None,
        candidate=data.get("candidate") or None,
    )}, 201)


@api("POST", "auth", 8)
def login(request):
    return {"token": identity.login(**_phone_input(request, password=_secret()))}


@api("POST", "auth", 8)
def logout(request):
    _account(request)
    identity.logout(request.headers["Authorization"].partition(" ")[2])
    return HttpResponse(status=204)


@api("POST", "auth", 8)
def recovery(request):
    identity.queue_recovery(**_phone_input(request))
    return HttpResponse(status=204)


@api("POST", "auth", 8)
def reset_password(request):
    identity.reset_password(**checked_params(json_body(request), token=_token(), password=_secret()))
    return HttpResponse(status=204)


@api("POST", "auth", 8)
def lost_chat_challenge(request):
    return _status({"challenge": identity.begin_lost_chat_recovery(**_phone_input(request))}, 202)


@api("POST", "auth", 8)
def lost_chat_reset(request):
    data = _phone_input(request, challenge=_token(), proof=text(150, trim_whitespace=False), password=_secret())
    identity.complete_lost_chat_recovery(data["phone"], data["challenge"], data["proof"], data["password"])
    return HttpResponse(status=204)


@api("POST", "auth", 8)
def change_password(request):
    account = _account(request)
    data = checked_params(json_body(request), current_password=_secret(), password=_secret())
    identity.change_password(account, data["current_password"], data["password"])
    return HttpResponse(status=204)


@api("GET")
def profile(request):
    return identity.profile(None, session_token=_bearer_token(request))


@api("POST")
def binding_code(request):
    return {"code": identity.challenge("bind", _account(request))}


@api("POST", "auth", 8)
def unbind_telegram(request):
    account = _account(request)
    identity.unbind_telegram(account, checked_params(json_body(request), password=_secret())["password"])
    return HttpResponse(status=204)


@api("GET")
def results(request):
    with _student_read(request) as token:
        filters = checked_params(request.GET, course_id=integer(required=False), academic_year_id=integer(required=False),
                                 page=integer(required=False))
        return academic.student_results_page(None, filters.get("course_id"), filters.get("academic_year_id"),
                                             page=filters.get("page", 1), session_token=token)


@api("GET", "marks-source-download", 30)
def marks_source(request, scope):
    from .web_urls import _pdf

    return _pdf(publication.download_marks_source(_account(request), scope), f"faheem-marks-{scope}.pdf",
                inline=request.GET.get("preview") == "1")


@api("POST", "report", 8)
def request_report(request):
    account = _account(request)
    data = checked_params(json_body(request), scope=integer(required=False))
    return _status({"id": reports.request_report(account, data.get("scope"))}, 202)


@api("GET", "report", 30)
def report_status(request, report_id):
    return reports.report_status(_account(request), report_id)


@api("GET")
def search_record(request):
    with _student_read(request) as token:
        return academic.record_search(None, **record_filters(request.GET), session_token=token)["items"]


def record_filters(params):
    data = checked_params(params, name=text(150, required=False, allow_blank=True),
                          academic_year_id=integer(required=False), exam_number=text(32, required=False, allow_blank=True),
                          course_id=integer(required=False), university_id=text(64, required=False, allow_blank=True),
                          page=integer(1000, required=False))
    return {"name": data.get("name", ""), "year": data.get("academic_year_id"), "exam": data.get("exam_number") or None,
            "course": data.get("course_id"), "university_id": data.get("university_id") or None, "page": data.get("page", 1)}


@api("POST", "directory-search", 15)
def directory_search(request):
    return academic.record_search(_account(request), directory=True, **record_filters(json_body(request)))


@api("POST", "public-directory-search", 15)
def public_directory_search(request):
    return academic.visitor_directory_search(**record_filters(json_body(request)))


@api("POST")
def claim(request):
    account = _account(request)
    return _status({"claim": identity.request_claim(account, checked_params(json_body(request), code=_token())["code"])}, 202)


@api("POST")
def provisional(request):
    account = _account(request)
    name = checked_params(json_body(request), name=text(150))["name"]
    return _status({"record_id": identity.provisional_record(account, name)}, 201)


@api("POST", "claim-candidates", 8)
def claim_candidates(request):
    account = _account(request)
    data = checked_params(json_body(request), year=s.IntegerField(min_value=1900, max_value=2200),
                          university_id=text(64, required=False, allow_blank=True))
    candidates = identity.claim_candidates(account, data["year"], data.get("university_id") or None)
    return {"candidates": candidates, "limit": candidates.limit, "truncated": candidates.truncated}


@api("POST", "claim-selection", 8)
def select_candidate(request):
    account = _account(request)
    data = checked_params(json_body(request), candidate=_token())
    return _status({"claim": identity.select_candidate(account, data["candidate"])}, 202)


@api("GET")
def claim_status(request):
    return identity.claim_status(_account(request))


@api("GET")
def courses(request):
    return academic.search_courses(checked_params(request.GET, q=text(100))["q"])


@api("GET")
def rankings(request):
    _account(request)
    filters = checked_params(request.GET, scope=s.ChoiceField(choices=["course", "study_year", "department", "overall"]),
                             key=text(40, required=False, allow_blank=True), details=s.BooleanField(required=False))
    board = academic.ranking_board(filters["scope"], filters.get("key", ""))
    response = JsonResponse(board) if filters.get("details") else JsonResponse(board["items"], safe=False)
    response["X-Ranking-State"] = board["state"]
    return response


def library_filters(query):
    filters = checked_params(query, course_id=integer(required=False), academic_year_id=integer(required=False),
                             study_year=integer(5, required=False), q=text(100, required=False, allow_blank=True),
                             page=integer(100_000, required=False), archive=s.BooleanField(required=False),
                             department=s.RegexField(r"\A[A-Za-z0-9_-]{1,32}\Z", required=False, allow_blank=True),
                             semester=integer(2, required=False),
                             category=s.ChoiceField(choices=content.MATERIAL_TYPES, required=False, allow_blank=True))
    return {"course": filters.get("course_id"), "academic_year": filters.get("academic_year_id"),
            "study_year": filters.get("study_year"), "search": filters.get("q", ""), "page": filters.get("page", 1),
            "archive": filters.get("archive", False), "category": filters.get("category") or None,
            "department": filters.get("department") or None, "semester": filters.get("semester")}


@api("GET")
def library(request):
    with _student_read(request) as token:
        data = content.catalogue(**library_filters(request.GET), session_token=token)
    page, last = data["current_page"], data["last_page"]
    base = request.build_absolute_uri(request.path)

    def page_url(number):
        params = request.GET.copy()
        params["page"] = number
        return f"{base}?{params.urlencode()}"

    previous = page_url(page - 1) if page > 1 else None
    following = page_url(page + 1) if page < last else None
    pages = list(range(1, last + 1)) if last <= 14 else sorted({1, 2, last - 1, last,
             *range(max(1, page - 3), min(last, page + 3) + 1)})
    links = [{"url": previous, "label": "&laquo; Previous", "active": False}]
    previous_page = 0
    for number in pages:
        if number > previous_page + 1:
            links.append({"url": None, "label": "...", "active": False})
        links.append({"url": page_url(number), "label": str(number), "active": number == page})
        previous_page = number
    links.append({"url": following, "label": "Next &raquo;", "active": False})
    offset = (page - 1) * data["per_page"]
    return {**data, "path": base, "first_page_url": page_url(1), "last_page_url": page_url(last),
            "prev_page_url": previous, "next_page_url": following, "links": links,
            "from": offset + 1 if data["data"] else None, "to": offset + len(data["data"]) if data["data"] else None}


def resource_filters(params, *, software=False):
    scope = "course_id" if software else "academic_year_id"
    return checked_params(params, q=text(100, required=False, allow_blank=True),
                          page=integer(content.RESOURCE_MAX_PAGE, required=False), **{scope: integer(required=False)})


def resource_page_url(request, page):
    if page is None:
        return None
    params = request.GET.copy()
    params["page"] = page
    return f"{request.path}?{params.urlencode()}"


def _resource_response(request, catalogue):
    response = JsonResponse(catalogue["items"], safe=False)
    links = [f'<{resource_page_url(request, catalogue[key])}>; rel="{relation}"'
             for key, relation in (("previous", "prev"), ("next", "next")) if catalogue[key]]
    if links:
        response["Link"] = ", ".join(links)
    return response


@api("GET")
def resources(request, course):
    _account(request)
    filters = resource_filters(request.GET)
    return _resource_response(request, content.resources(course, academic_year=filters.get("academic_year_id"),
                              search=filters.get("q", ""), page=filters.get("page", 1), page_size=100))


@api("GET")
def software(request):
    _account(request)
    filters = resource_filters(request.GET, software=True)
    return _resource_response(request, content.resources(filters.get("course_id"), "software",
                              search=filters.get("q", ""), page=filters.get("page", 1), page_size=100))


@api("POST", "software", 8)
def draft_software(request):
    account = _account(request)
    raw = json_body(request)
    data = checked_params(
        raw,
        course_id=integer(),
        title=text(150),
        url=text(300),
        description=text(500, required=False, allow_blank=True),
        platform=text(100, required=False, allow_blank=True),
        version=text(100, required=False, allow_blank=True),
        requirements=text(500, required=False, allow_blank=True),
        academic_year=s.IntegerField(min_value=1900, max_value=2200, required=False, allow_null=True),
    )
    steps = raw.get("setup_steps")
    require(isinstance(steps, list), 422)
    att_id = raw.get("attachment_contribution_id")
    if att_id is not None:
        require(isinstance(att_id, str), 422)
    entry = content.submit_software_guide(
        account, data["course_id"], data["title"], data["url"], data.get("description", ""),
        platform=data.get("platform") or None, version=data.get("version") or None,
        requirements=data.get("requirements") or None, setup_steps=steps,
        attachment_contribution_id=att_id, academic_year=data.get("academic_year"),
    )
    return _status({"id": entry}, 201)


@api("GET", "library-download", 30)
def download(request, material):
    from .web_urls import _pdf

    _account(request)
    return _pdf(content.download_material(material), "faheem-resource.pdf", inline=request.GET.get("preview") == "1")


@api("GET")
def library_navigation(request):
    _account(request)
    filters = library_filters(request.GET)
    if "archive" not in request.GET:
        filters["archive"] = True
    return content.library_navigation(**{key: value for key, value in filters.items() if key not in {"page", "search"}})


@api("GET")
def study_tips(request, course):
    _account(request)
    return content.published_tips(course)


@api("POST", "material-report", 8)
def report_material(request, material):
    account = _account(request)
    data = checked_params(json_body(request), reason=s.ChoiceField(choices=["rights", "incorrect", "privacy", "other"]))
    return _status({"report": content.report_material(account, material, data["reason"])}, 202)


@api("GET")
def my_tips(request):
    return content.owned_tips(_account(request))


@api("POST", "study-tips", 8)
def draft_tip(request):
    account = _account(request)
    data = checked_params(json_body(request), course=integer(), year=s.IntegerField(min_value=1900, max_value=2200, required=False, allow_null=True),
                          rights=text(150), title=text(150), body=text(2000))
    return _status({"id": content.create_tip(account, data["course"], data.get("year"), data["rights"], data["title"], data["body"])}, 201)


@api("POST", "study-tips", 8)
def change_tip(request, entry):
    account = _account(request)
    raw = json_body(request)
    if raw.get("action") == "submit":
        content.submit_tip(account, entry)
    else:
        require(raw.get("action") == "edit", 422)
        content.edit_tip(account, entry, **checked_params(raw, title=text(150), body=text(2000)))
    return HttpResponse(status=204)


@api("POST", "guide", 8)
def request_guide(request):
    account = _account(request)
    data = checked_params(json_body(request), course_id=integer(), topic=text(100),
                          scope=integer(required=False), minutes=s.IntegerField(min_value=10, max_value=180, required=False))
    course = data.pop("course_id")
    return _status({"id": content.request_guide(account, course, **data)}, 202)


@api("GET")
def guide_assessments(request, course):
    _account(request)
    return content.guide_assessments(course)


@api("GET")
def guide(request, guide_id):
    return content.guide_detail(_account(request), guide_id)


@api("POST", "guide", 8)
def refresh_guide(request, guide_id):
    return _status({"id": content.refresh_guide(_account(request), guide_id)}, 202)


@api("GET")
def contributions(request):
    account = _account(request)
    data = checked_params(request.GET, page=integer(1000, required=False))
    return content.contribution_history(account, data.get("page", 1))


@api("GET")
def contribution(request, entry):
    return content.contribution_history(_account(request), entry=entry)


urlpatterns = [
    path("health/ready", ready),
    path("telegram/webhook", webhook),
    path("telegram/webhook/", webhook),
    path("auth/registration/challenge", registration_challenge),
    path("auth/registration/candidates", registration_candidates),
    path("auth/registration", register),
    path("auth/login", login),
    path("auth/logout", logout),
    path("auth/recovery", recovery),
    path("auth/recovery/reset", reset_password),
    path("auth/recovery/lost-chat/challenge", lost_chat_challenge),
    path("auth/recovery/lost-chat", lost_chat_reset),
    path("auth/password", change_password),
    path("student/profile", profile),
    path("student/telegram-code", binding_code),
    path("student/telegram-unbind", unbind_telegram),
    path("student/results", results),
    path("student/results/<int:scope>/source", marks_source),
    path("student/reports", request_report),
    path("student/reports/<uuid:report_id>", report_status),
    path("student/record-search", search_record),
    path("student/directory-search", directory_search),
    path("public/directory-search", public_directory_search),
    path("student/claims", claim),
    path("student/claims/provisional", provisional),
    path("student/claims/candidates", claim_candidates),
    path("student/claims/select", select_candidate),
    path("student/claims/status", claim_status),
    path("courses", courses),
    path("courses/<int:course>/resources", resources),
    path("courses/<int:course>/guide-assessments", guide_assessments),
    path("courses/<int:course>/study-tips", study_tips),
    path("student/study-tips", my_tips),
    path("student/study-tips/draft", draft_tip),
    path("student/study-tips/<uuid:entry>", change_tip),
    path("student/contributions", contributions),
    path("student/contributions/<uuid:entry>", contribution),
    path("rankings", rankings),
    path("library", library),
    path("library/navigation", library_navigation),
    path("library/software", software),
    path("library/software/draft", draft_software),
    path("library/<uuid:material>", download),
    path("library/<uuid:material>/report", report_material),
    path("guides", request_guide),
    path("guides/<uuid:guide_id>", guide),
    path("guides/<uuid:guide_id>/refresh", refresh_guide),
]
