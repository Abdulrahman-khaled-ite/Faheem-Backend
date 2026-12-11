import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import httpx
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.db import transaction
from django.utils.timezone import localtime

from . import academic, admin_access, content, identity, identity_repair, operations, reference, reports
from .http import rate_limit
from .support import Rejected, config, encoded, execute, insert, one, query, recovery_held, require, seal, unseal


@dataclass(frozen=True)
class ContributionPreview:
    entry: str


@dataclass(frozen=True)
class ProcessingEvidence:
    operation_id: str


class Telegram:
    def __init__(self, token=None):
        self.token = config("telegram_token") if token is None else token

    def call(self, method, parameters):
        if not self.token:
            return {"ok": False}
        try:
            response = httpx.post(f"https://api.telegram.org/bot{self.token}/{method}", json=parameters,
                                  timeout=httpx.Timeout(8, connect=3))
            if response.is_server_error:
                return None
            result = response.json()
            return result if isinstance(result, dict) else None
        except (httpx.RequestError, ValueError):
            return None

    def message(self, chat, text):
        result = (self.call("sendMessage", {"chat_id": chat, "text": text}) or {}).get("ok")
        return "sent" if result is True else ("failed" if result is False else "unknown")

    def document(self, chat, body, *, filename="faheem-results.pdf", media_type="application/pdf"):
        try:
            result = httpx.post(f"https://api.telegram.org/bot{self.token}/sendDocument",
                                data={"chat_id": str(chat)}, files={"document": (filename, body, media_type)},
                                timeout=httpx.Timeout(25, connect=4))
            if result.is_server_error:
                return "unknown"
            return "sent" if result.is_success and result.json().get("ok") is True else "failed"
        except (httpx.RequestError, ValueError):
            return "unknown"

    def pdf(self, file_id):
        metadata = (self.call("getFile", {"file_id": file_id}) or {}).get("result") or {}
        path = metadata.get("file_path", "")
        if not re.fullmatch(r"documents/[A-Za-z0-9_.-]+", path) or metadata.get("file_size", float("inf")) > config("pdf_limit"):
            return None
        url = f"https://api.telegram.org/file/bot{self.token}/{path}"
        with httpx.stream("GET", url, timeout=httpx.Timeout(15, connect=3)) as response:
            if not response.is_success:
                return None
            data = bytearray()
            for chunk in response.iter_bytes(65536):
                if len(data) + len(chunk) > config("pdf_limit"):
                    return None
                data.extend(chunk)
        return bytes(data) if data.startswith(b"%PDF-") else None


def accept_update(update):
    require(isinstance(update, dict) and type(update.get("update_id")) is int and 0 <= update["update_id"] < 2**63, 422)
    message = update.get("message")
    if not isinstance(message, dict):
        return
    sender, chat = message.get("from"), message.get("chat")
    if not isinstance(sender, dict) or not isinstance(chat, dict):
        return
    actor = sender.get("id")
    if type(actor) is not int or not 0 < actor < 2**63 or sender.get("is_bot", True) or chat.get("type") != "private" or chat.get("id") != actor:
        return
    text, document, file_id = message.get("text", ""), message.get("document"), None
    if (isinstance(document, dict) and document.get("mime_type") == "application/pdf"
            and type(document.get("file_size")) is int and 0 < document["file_size"] <= config("pdf_limit")
            and isinstance(document.get("file_id"), str) and len(document["file_id"]) <= 250
            and isinstance(message.get("caption"), str)):
        text, file_id = message["caption"], document["file_id"]
    if isinstance(text, str) and len(text.encode()) <= 4096:
        insert("telegram_updates", {"update_id": update["update_id"], "payload": seal(encoded([actor, text, file_id]).encode())},
               ignore=True)


def handle_one(telegram):
    with transaction.atomic():
        update = one("""
            SELECT * FROM faheem_mvp.telegram_updates WHERE completed_at IS NULL ORDER BY update_id LIMIT 1 FOR UPDATE SKIP LOCKED
        """)
        if not update:
            return False
        reply = None
        try:
            actor, text, document = json.loads(unseal(update["payload"]))
        except (InvalidToken, ValueError):
            # A malformed or obsolete envelope must never block subsequent updates.
            pass
        else:
            try:
                rate_limit(f"telegram-command:{actor}", 30)
                with transaction.atomic():
                    reply = command(actor, text.strip(), document)
            except Rejected:
                reply = "تعذّر تنفيذ هذا الطلب. تحقّق من الصلاحية أو البيانات."
        execute("UPDATE faheem_mvp.telegram_updates SET completed_at=now(),payload='' WHERE update_id=%s", (update["update_id"],))
    if isinstance(reply, ContributionPreview):
        try:
            sent = content.preview_contribution(actor, reply.entry, telegram)
        except (Rejected, httpx.HTTPError, ValueError):
            sent = False
        reply = (f"راجع الملف في هذه المحادثة ثم سجّل قرارك · /approve_content {reply.entry} EVIDENCE"
                 if sent else "تعذّر إرسال ملف المراجعة المعتمد.")
    if isinstance(reply, ProcessingEvidence):
        try:
            require(not recovery_held(), 503)
            _with_scope(actor, "operations")
            evidence = operations.export_processing_evidence(reply.operation_id)
            identity.audit("processing_evidence_exported", actor, reply.operation_id)
            sent = telegram.document(actor, encoded(evidence).encode(), filename="faheem-processing-evidence.json",
                                     media_type="application/json")
        except Rejected:
            sent = "failed"
        reply = None if sent == "sent" else "تعذّر إرسال ملخص أدلة المعالجة."
    if reply:
        telegram.message(actor, reply[:4000])
    return True


def dispatch_updates(telegram):
    for _ in range(50):
        if not handle_one(telegram):
            break
    identity.dispatch_recovery(telegram.message)


def _split(value, count):
    parts = value.split(maxsplit=count - 1)
    return parts + [""] * (count - len(parts))


def _id(value):
    require(re.fullmatch(r"[0-9]{1,19}", value) and 0 < int(value) < 2**63, 422)
    return int(value)


def _uuid(value):
    try:
        return str(UUID(value))
    except ValueError:
        require(False, 422)


def _evidence(value):
    require(len(value) >= 3 and identity.EVIDENCE.fullmatch(value), 422)
    return value


def _with_scope(actor, scope):
    require(admin_access.allows(actor, scope), 403)


def _account_portal(path):
    origin = settings.MVP_PUBLIC_URL.rstrip("/")
    try:
        url = urlsplit(origin)
    except ValueError:
        require(False, 503)
    require(url.hostname and not url.username and not url.password and not url.query and not url.fragment
            and (url.scheme == "https" or (settings.DEBUG and url.scheme == "http")), 503)
    return origin + path


def _page_argument(argument):
    parts = argument.rsplit(maxsplit=1)
    if parts and re.fullmatch(r"p[1-9][0-9]{0,3}", parts[-1]):
        return (" ".join(parts[:-1]), int(parts[-1][1:]))
    return argument, 1


def _page_lines(lines, page, command_text, empty):
    pages, current, size = [], [], 0
    for line in lines:
        length = len(line.encode("utf-16-le")) // 2 + 1
        if current and (len(current) >= 10 or size + length > 3000):
            pages.append(current)
            current, size = [], 0
        current.append(line)
        size += length
    if current:
        pages.append(current)
    if page > len(pages):
        return empty
    rows = pages[page - 1]
    if page > 1:
        rows.append(f"السابق · {command_text} p{page - 1}")
    if page < len(pages):
        rows.append(f"التالي · {command_text} p{page + 1}")
    return "\n".join(rows)


def _resource_lines(lines, catalogue, command_text, empty):
    rows = lines or [empty]
    if catalogue["previous"]:
        rows.append(f"السابق · {command_text} p{catalogue['previous']}")
    if catalogue["next"]:
        rows.append(f"التالي · {command_text} p{catalogue['next']}")
    return "\n".join(rows)


def _student_resources(name, argument, origin):
    args, page = _page_argument(argument)
    scope, _, search = args.partition("|")
    search = search.strip()
    if name == "/software":
        course = _id(scope.strip()) if scope.strip() else None
        catalogue = content.resources(course, "software", search=search, page=page, page_size=4)
    else:
        course_text, _, year = scope.strip().partition(" ")
        course = _id(course_text)
        year = year.strip()
        require(not year or year.startswith("year="), 422)
        catalogue = content.resources(course, academic_year=_id(year[5:]) if year else None,
                                      search=search, page=page, page_size=4)
    lines = []
    for item in catalogue["items"]:
        url = item["url"] or f"{origin}/library/{item['material_id']}?preview=1"
        metadata = [item["course"], item["academic_year"], item["attribution"], item["software_platform"],
                    item["software_version"], item["software_requirements"], item["description"]]
        line = " · ".join(filter(None, [item["title"], *metadata, url]))
        if len(line.encode("utf-16-le")) // 2 > 900:
            params = urlencode({"course_id": item["course_id"], "q": item["title"][:40]})
            fallback = f"/library/software?{params}" if item["url"] else f"/zanqa/{item['course_id']}"
            line = f"{item['title'][:150]} · {_account_portal(fallback)}"
        lines.append(line)
    return _resource_lines(lines, catalogue, f"{name} {args}".rstrip(), "لا توجد موارد مطابقة.")


def _search_command(account, name, argument):
    args, page = _page_argument(argument)
    term, _, filters = args.partition("|")
    data = {}
    for item in filters.split():
        key, separator, value = item.partition("=")
        require(separator and key in {"year", "exam", "course"} and key not in data, 422)
        data[key] = value if key == "exam" else _id(value)
    result = academic.record_search(account, name=term.strip(), directory=name == "/directory", page=page, **data)
    lines = [" · ".join(filter(None, (item["official_name"], item.get("department")))) for item in result["items"]]
    if result["has_more"]:
        lines.append(f"التالي · {name} {args} p{page + 1}")
    return "\n".join(lines) or "لا توجد نتائج مطابقة."


def _evaluation_lines(result):
    for period in reversed(result["academic_periods"]):
        value = period["result"]
        status = {"pass": "ناجح", "promoted": "منقول", "fail": "راسب"}.get(value.get("promotion"), "قيد التقييم")
        header = f"{period['label']} · {status}"
        if period["updating"]:
            header += f" · قيد التحديث · آخر تقييم {period['computed_at']:%Y-%m-%d}"
        if period["policy_version"]:
            header += f" · القواعد {period['policy_version']}"
        yield header
        if value.get("cumulative") is not None:
            yield f"التراكمي · {value['cumulative']}%"
        for year, average in value.get("annual", {}).items():
            if average is not None:
                yield f"معدل مقررات السنة {year} · {average}%"
        for label, key in (("محمول", "carried"), ("لم يُجتز", "outstanding"), ("بلا محاولة", "unattempted")):
            for course in period[key]:
                yield f"{period['label']} · {label} · {course}"
        for course in period["course_attempts"]:
            yield f"{course['name']} · المحاولات {course['count']}" + (" · نجاح بالمساعدة" if course["assisted"] else "")
        for key, label in (("graduation_eligible", "التخرج"), ("supplementary_eligible", "الدورة التكميلية")):
            if value.get(key) is not None:
                yield f"{label} · " + ("مؤهل" if value[key] else "غير مؤهل")


def _library_command(argument, origin):
    args, page = _page_argument(argument)
    first, _, rest = args.partition(" ")
    browse = first == "browse"
    scope = rest if browse else args
    filters = {}
    if scope.isdecimal():
        filters["course"] = _id(scope)
    else:
        for part in scope.split():
            key, sep, value = part.partition("=")
            require(sep and key in {"course", "study_year", "academic_year", "archive", "semester", "department", "category"}
                    and key not in filters, 422)
            if key == "archive":
                require(value in {"0", "1"}, 422)
                filters[key] = value == "1"
            elif key == "department":
                require(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value), 422)
                filters[key] = value
            elif key == "category":
                require(value in content.MATERIAL_TYPES, 422)
                filters[key] = value
            else:
                filters[key] = _id(value)
    empty = "لا توجد مواد مطابقة."
    command_text = f"/library {args}".rstrip()
    if browse:
        navigation = content.library_navigation(**{"archive": False, **filters})

        def branch(prefix, **values):
            params = {**filters, **values}
            return prefix + "".join(f" {key}={int(value) if type(value) is bool else value}"
                                    for key, value in params.items() if value is not None)

        if filters.get("course"):
            lines = [f"كل مواد المقرر · {branch('/library', academic_year=None)}"]
            lines.extend(f"{year['label']} · {branch('/library', academic_year=year['id'])}"
                         for year in navigation["academic_years"])
        elif filters.get("study_year"):
            lines = (f"{course['name']} · {branch('/library browse', course=course['id'])}" for course in navigation["courses"])
        else:
            lines = (f"السنة {year['id']} · {branch('/library browse', study_year=year['id'])}" for year in navigation["study_years"])
        return _page_lines(lines, page, command_text, empty)

    catalogue = content.catalogue(page=page, per_page=4, **filters)
    lines = []
    for item in catalogue["data"]:
        labels = [item["title"][:160], item["course"][:100], content.MATERIAL_TYPES[item["category"]], item["academic_year"]]
        if item["archived_at"]:
            labels.append("نسخة مؤرشفة")
        url = f"{origin}/library/{item['id']}"
        lines.append(" · ".join(filter(None, labels)) + f"\nمعاينة · {url}?preview=1\nتنزيل · {url}")
    if page > 1:
        lines.append(f"السابق · {command_text} p{page - 1}")
    if page < catalogue["last_page"]:
        lines.append(f"التالي · {command_text} p{page + 1}")
    return "\n".join(lines) or empty


def _student_command(actor, name, argument):
    account = identity.telegram_account(actor)
    if not account and name in {"/results", "/profile"}:
        return "اربط حسابك من بوابة فهيم أولاً."
    require(account, 403)
    origin = settings.MVP_PUBLIC_URL.rstrip("/")
    if name in {"/my_contributions", "/contribution_status"}:
        states = {"submitted": "قيد المراجعة", "approved": "معتمدة وقيد النشر", "rejected": "مرفوضة",
                  "published": "منشورة", "withdrawn": "أُزيلت من النشر"}
        if name == "/contribution_status":
            item = content.contribution_history(account, entry=_uuid(argument))
            line = f"{item['title']} · {states[item['state']]}"
            return f"{line}\n{origin}/library/{item['material_id']}" if item["material_id"] else line
        args, page = _page_argument(argument)
        require(not args, 422)
        history = content.contribution_history(account, page)
        lines = [f"{item['title']} · {states[item['state']]}\n/contribution_status {item['id']}"
                 for item in history["items"]]
        if history["has_more"]:
            lines.append(f"التالي · {name} p{page + 1}")
        return "\n".join(lines) or "لا توجد مساهمات."
    if name in {"/find_record", "/directory"}:
        return _search_command(account, name, argument)
    if name == "/courses":
        return "\n".join(f"{row['id']} · {row['name']}" for row in academic.search_courses(argument)) or "لا توجد مقررات مطابقة."
    if name == "/evaluation":
        args, page = _page_argument(argument)
        require(not args, 422)
        return _page_lines(_evaluation_lines(academic.student_results(account)), page, name, "لا يوجد تقييم متاح.")
    if name == "/report_status":
        item = reports.report_status(account, _uuid(argument))
        return f"حالة التقرير · {item['state']}"
    if name == "/report_content":
        material, reason = _split(argument, 2)
        return "أُرسل البلاغ للمراجعة · " + content.report_material(account, _uuid(material), reason)
    if name == "/profile":
        return identity.profile(account)["display_name"]
    if name in {"/results", "/report", "/progress"}:
        args, page = _page_argument(argument)
        result = academic.student_results(account, course=_id(args) if name == "/results" and args else None)
        if name == "/progress":
            bars = ["تطوّر النتائج · متوسط أحدث علامة رقمية لكل مقرر"]
            for row in result["progress"]:
                filled = round(float(row["mean"]) / 10)
                bars.append(f"{row['year']} · {row['mean']}%\n" + "■" * filled + "□" * (10 - filled))
            return _page_lines(bars, page, name, "لا توجد علامات رقمية منشورة.") if len(bars) > 1 else "لا توجد علامات رقمية منشورة."
        if name == "/report":
            scope = _id(argument) if argument else None
            require(any(scope is None or row["scope_id"] == scope for row in result["attempts"]), 404)
            if config("pdf_renderer") and config("telegram_token"):
                return "متابعة حالة التقرير · /report_status " + reports.request_report(account, scope)
            path = "/report" if scope is None else f"/report/{scope}"
            return f"افتح التقرير بعد تسجيل الدخول إلى بوابة فهيم · {origin}{path}"
        marks = []
        for row in result["attempts"]:
            mark = row["final_mark"] if row["final_mark"] is not None else "قيد التحقق"
            suffix = " · قيد التحديث" if row["phase"] == "updating" else ""
            marks.append(f"{row['course']} · {row['academic_year']} · {row['session']} · {mark}{suffix}"
                         f" · نشر الكلية {row['publication_version']}")
        marks.extend(f"{row['course']} · {row['academic_year']} · {row['session']} · قيد التحقق" for row in result["pending"])
        return _page_lines(marks, page, f"{name} {args}".rstrip(), "لا توجد نتائج متاحة لحسابك.")
    if name == "/library":
        return _library_command(argument, origin)
    if name in {"/zanqa", "/software"}:
        return _student_resources(name, argument, origin)
    if name == "/tips":
        return "\n\n".join(f"{row['title']} · {row['academic_year']}\n{row['body']}"
                           for row in content.published_tips(_id(argument))[:2]) or "لا توجد نصائح لهذا المقرر."
    if name == "/tip_draft":
        course, year, rights, message = _split(argument, 4)
        title, divider, body = message.partition("|")
        require(divider and 1900 <= _id(year) <= 2200, 422)
        entry = content.create_tip(account, _id(course), _id(year), _evidence(rights), title, body)
        return f"تم حفظ المسودة. لإرسالها للمراجعة · /tip_submit {entry}"
    if name == "/tip_edit":
        entry, message = _split(argument, 2)
        title, divider, body = message.partition("|")
        require(divider, 422)
        content.edit_tip(account, _uuid(entry), title, body)
        return "تم تحديث المسودة."
    if name == "/tip_submit":
        content.submit_tip(account, _uuid(argument))
        return "أُرسلت النصيحة للمراجعة."
    if name == "/my_tips":
        return "\n".join(f"{row['state']} · {row['id']} · {row['title']}"
                         for row in content.owned_tips(account)[:15]) or "لا توجد مسودات أو طلبات."
    if name == "/rankings":
        args, page = _page_argument(argument)
        scope, key = _split(args, 2)
        board = academic.ranking_board(scope or "overall", key)
        labels = {"overall": "الترتيب العام", "study_year": "ترتيب السنة الدراسية",
                  "department": "ترتيب القسم", "course": "ترتيب المقرر والدورة"}
        context = board["context"]
        cohort = f"السنة الدراسية {context['study_year']}" if context.get("study_year") else None
        heading = [labels[board["scope"]], cohort, context.get("academic_year"), context.get("department"),
                   context.get("course"), context.get("session")]
        lines = [" · ".join(filter(None, heading)), "الدرجات المتساوية تشترك في المرتبة."]
        if board["as_of"]:
            lines.append(f"آخر تحديث · {localtime(board['as_of']):%Y-%m-%d %H:%M}")
        policies = board["policy_versions"]
        if policies:
            label = "نسخة القواعد · " + "، ".join(policies[:3])
            if len(policies) > 3:
                label += f" · {len(policies) - 3} نسخ أخرى"
            lines.append(label)
        states = {"updating": "الترتيب قيد التحديث. تظهر النتائج الجاهزة حالياً فقط.",
                  "pending": "النتائج الرسمية قيد الانتظار."}
        if board["state"] in states:
            lines.append(states[board["state"]])
        entries = (f"{row['position']} · {row['participant']} · {row['score']}" for row in board["items"])
        return "\n".join(lines + [_page_lines(entries, page, f"{name} {board['scope']} {board['key']}".rstrip(),
                                                "لا يتوفر ترتيب معتمد لهذا النطاق.")])
    if name == "/claim":
        require(identity.TOKEN.fullmatch(argument), 422)
        return "طلب الربط قيد المراجعة · " + identity.request_claim(account, argument)
    if name == "/claim_candidates":
        year, student_id = _split(argument, 2)
        year = _id(year)
        require(1900 <= year <= 2200 and len(student_id) <= 64, 422)
        rows = identity.claim_candidates(account, year, student_id or None)
        return "\n".join(f"{row['official_name']} · {row['academic_year']} · {row['department'] or ''}\n"
                         f"/select_candidate {row['candidate']}" for row in rows) or "لم يُعثر على سجل مطابق."
    if name == "/select_candidate":
        return "طلب الربط قيد المراجعة · " + identity.select_candidate(account, argument)
    if name == "/provisional":
        identity.provisional_record(account, identity.profile(account)["display_name"])
        return "تم إنشاء سجل أكاديمي مؤقت."
    if name == "/guide":
        course, topic = _split(argument, 2)
        options = {}
        while match := re.match(r"(scope|minutes)=([0-9]{1,19})\s+", topic):
            key, value = match.groups()
            require(key not in options, 422)
            options[key] = _id(value)
            topic = topic[match.end():]
        return "عرض حالة الطلب · /guide_status " + content.request_guide(account, _id(course), topic, **options)
    if name == "/guide_exams":
        args, page = _page_argument(argument)
        lines = (f"{assessment['scope_id']} · {assessment['academic_year']} · {assessment['session']}"
                 for assessment in content.guide_assessments(_id(args)))
        return _page_lines(lines, page, f"{name} {args}", "لا توجد دورات لها مصادر مراجعة معتمدة.")
    args, phase_page = _page_argument(argument)
    guide = content.guide_detail(account, _uuid(args))
    plan = guide.get("plan", {})
    if plan.get("type") == "generated":
        lines = [f"{step['instruction']} · {step['minutes']} دقيقة\n{step['citation']['quote']}\n"
                 f"{origin}/library/{step['citation']['source_id']}"
                 for step in plan["steps"]]
    else:
        lines = [item["quote"] for item in guide["guide"] or []]
        if plan:
            lines[:0] = [f"خطة المراجعة بالمقتطفات · {plan['review_minutes']} دقيقة", *plan["steps"]]
    if guide["state"] == "queued":
        lines.insert(0, "الدليل قيد الإعداد.")
    elif guide["state"] == "source_only":
        lines.insert(0, "الدليل غير متاح. يمكنك الرجوع إلى المصادر أدناه." if guide["sources"]
                     else "دليل المراجعة غير متاح حالياً.")
    if assessment := guide.get("assessment"):
        lines.insert(0, f"{assessment['academic_year']} · {assessment['session']}")
    lines.extend(f"{source['title']} · {origin}/library/{source['id']}" for source in guide["sources"])
    return _page_lines(lines, phase_page, f"{name} {args}", "دليل المراجعة غير متاح حالياً.")


_STUDENT = {"/results", "/profile", "/report", "/progress", "/evaluation", "/courses", "/find_record", "/directory", "/library", "/zanqa", "/software", "/rankings", "/guide", "/guide_status", "/guide_exams", "/claim",
            "/claim_candidates", "/select_candidate", "/provisional", "/tips", "/tip_draft", "/tip_edit",
            "/tip_submit", "/my_tips", "/report_status", "/report_content", "/my_contributions", "/contribution_status"}
_EVIDENCED_ACTIONS = {
    "/approve_claim": ("identity", lambda actor, ref, proof: identity.approve_claim(ref, actor, proof)),
    "/activate_policy": ("policy", lambda actor, ref, proof: academic.activate_policy(ref, actor, proof)),
    "/resend": ("alerts", lambda actor, ref, proof: operations.resend(actor, ref, proof, proof.startswith("CONFIRM_UNKNOWN:"))),
    "/approve_content": ("content", lambda actor, ref, proof: content.review_contribution(actor, ref, proof, True)),
    "/reject_content": ("content", lambda actor, ref, proof: content.review_contribution(actor, ref, proof, False)),
    "/takedown": ("content", lambda actor, ref, proof: content.withdraw(ref, actor, proof)),
    "/withdraw_resource": ("content", lambda actor, ref, proof: content.withdraw_resource(actor, ref, proof)),
}


_ADMIN_HELP = {
    "operations": "/health · /metrics · /stats · /operation ID · /operation_evidence ID · /retry_outbox ID EVIDENCE · /row_reviews ID [AFTER] · /reextract ID EVIDENCE · /pause ID REASON · /resume ID REASON · /rescan ROOT EVIDENCE · /sources [AFTER]",
    "publication": "/source_priority SCOPE · /copies SCOPE [AFTER] · /reconcile_copy COPY EVIDENCE · /source_root ROOT enable|disable EVIDENCE",
    "identity": "/users [AFTER] · /registration_audit [AFTER] · /claim_invite ACCOUNT RECORD EVIDENCE · /approve_claim ID EVIDENCE",
    "policy": "/policies [AFTER] · /policy ID · /stage_policy JSON · /activate_policy ID EVIDENCE · /confirm_year_end RECORD YEAR STUDY_YEAR EVIDENCE · /carried_override RECORD YEAR COURSE add|remove REASON EVIDENCE",
    "content": "/moderation · /review_content ID · /material_reports · /review_material_report ID withdraw|dismiss EVIDENCE · /review_tip ID · /moderate_tip ID approve|reject|withdraw EVIDENCE · /approve_content ID EVIDENCE · /reject_content ID EVIDENCE · /takedown ID EVIDENCE · /curate · /curate_software · /curated COURSE [p2] · /withdraw_resource ID EVIDENCE · /approve_excerpt",
    "alerts": "/resend ID EVIDENCE",
}


def _help(actor):
    lines = ["فهيم · /profile · /results [COURSE] · /report · /progress · /library · /zanqa · /guide · /claim"]
    if academic.ranking_enabled():
        lines.append("/rankings [overall] · /rankings study_year YEAR/ACADEMIC_YEAR · /rankings department CODE/YEAR/ACADEMIC_YEAR · /rankings course SCOPE")
    lines.extend(["/register PHONE · /verify_phone CODE · /account_recovery [PHONE] · /account_recovery_status · /bind CODE",
                  "/courses NAME · /results [COURSE] [p2] · /evaluation · /find_record NAME | year=ID exam=NUMBER course=ID",
                  "/library [course=ID study_year=1 academic_year=ID department=CODE semester=1 archive=1]"])
    if config("record_directory_approval"):
        lines.append("/directory NAME | year=ID exam=NUMBER course=ID")
    if config("content_reads"):
        lines.append("/library browse [archive=1] · /software [COURSE] [| NAME] [p2] · /zanqa COURSE [year=ID] [p2]")
        lines.append("/report_content MATERIAL rights|incorrect|privacy|other")
        lines.append("/guide_exams COURSE · /guide COURSE [scope=ID minutes=30] TOPIC")
    if config("academic_claims"):
        lines.append("/provisional")
        if config("claim_candidate_approval"):
            lines.append("/claim_candidates YEAR [UNIVERSITY_ID] · /select_candidate CODE")
    if config("contribution_policy"):
        lines.append("/tips COURSE · /my_tips · /tip_draft COURSE YEAR RIGHTS TITLE | TEXT · /tip_edit ID TITLE | TEXT · /tip_submit ID")
        lines.append("/my_contributions · /contribution_status ID")
    role = admin_access.admin_role(actor)
    if role:
        super_admin = role["role"] == "super_admin"
        lines.append("أوامر الإدارة العليا" if super_admin else "أوامر الإدارة")
        lines.extend(help_text for scope, help_text in _ADMIN_HELP.items() if super_admin or scope in role["scopes"])
        if super_admin:
            lines.append("/admin TELEGRAM_ID SCOPES")
            lines.append("/recovery_approver TELEGRAM_ID enable|disable EVIDENCE")
            lines.append("/audit [AFTER]")
        if super_admin or {"identity", "publication"} <= set(role["scopes"]):
            lines.append("/merge_records FROM TO EVIDENCE · /split_record FROM TO YEAR EVIDENCE")
            lines.append("/reconcile_annual FROM TO YEAR KEEP_EXAM EVIDENCE")
        if super_admin or {"identity", "operations"} <= set(role["scopes"]):
            lines.append("/resolve_row JOB ATTEMPT ROW reconciled|dismissed EVIDENCE")
        if super_admin or "content" in role["scopes"]:
            lines.append("/guide_source MATERIAL SCOPE EVIDENCE SECTION · /revoke_guide_source MATERIAL SCOPE EVIDENCE")
    if one("SELECT 1 FROM faheem_mvp.recovery_approvers WHERE telegram_id=%s AND active", (actor,)):
        lines.append("/request_recovery OLD NEW EVIDENCE · /recover ID")
    return "\n".join(lines)


def _listing(rows, command_name, cursor_key):
    if not rows:
        return "لا توجد نتائج إضافية."
    lines, size = [], 0
    for row in rows[:15]:
        line = encoded(row)
        length = len(line.encode("utf-16-le")) // 2 + 1
        if lines and size + length > 3500:
            break
        lines.append(line)
        size += length
    if len(rows) > len(lines):
        lines.append(f"{command_name} {rows[len(lines) - 1][cursor_key]}")
    return "\n".join(lines)


def _admin_listing(actor, name, argument):
    scope = "identity" if name in {"/users", "/registration_audit"} else "operations" if name == "/sources" else "publication"
    _with_scope(actor, scope)
    if name == "/users":
        rows = query("""
            SELECT a.id,a.created_at,EXISTS (SELECT 1 FROM faheem_mvp.telegram_bindings b WHERE b.account_id=a.id) AS bound,
              EXISTS (SELECT 1 FROM faheem_mvp.academic_account_links l WHERE l.account_id=a.id AND l.ended_at IS NULL) AS linked
            FROM faheem_mvp.student_accounts a WHERE a.id>%s ORDER BY a.id LIMIT 16
        """, (_id(argument) if argument else 0,))
        identity.audit("admin_user_list_read", actor, "students")
        return _listing(rows, name, "id")
    if name == "/registration_audit":
        rows = query("""
            SELECT id,created_at FROM faheem_mvp.security_audit WHERE action='student_registered' AND id>%s
            ORDER BY id LIMIT 16
        """, (_id(argument) if argument else 0,))
        identity.audit("registration_audit_read", actor, "registrations")
        return _listing(rows, name, "id")
    if name == "/sources":
        require(not argument or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", argument), 422)
        rows = query("""
            SELECT r.id,r.active,r.scope_id,s.state,s.error_code,s.next_attempt_at,
                CASE WHEN s.state='running' AND s.pending_folders='[]'::jsonb THEN 'reconciling'
                     WHEN s.state='running' THEN 'listing' END AS phase,
                (SELECT max(completed_at) FROM faheem_mvp.drive_scan_runs WHERE root_id=r.id) AS last_poll,
                (SELECT count(*) FROM faheem_mvp.drive_file_dispositions WHERE root_id=r.id) AS quarantine_count
            FROM faheem_mvp.faculty_roots r LEFT JOIN LATERAL (
                SELECT * FROM faheem_mvp.drive_scan_runs WHERE root_id=r.id ORDER BY started_at DESC LIMIT 1
            ) s ON true WHERE r.id>%s ORDER BY r.id LIMIT 16
        """, (argument,))
        return _listing(rows, name, "id")
    scope_id, after = _split(argument, 2)
    scope_id = _id(scope_id)
    if name == "/source_priority":
        source = operations.source_priority(scope_id)
        return encoded({key: source[key] for key in ("id", "root_id", "revision_id", "availability", "modified_at", "created_at")}
                       if source else {})
    rows = query("""
        SELECT m.id,m.revision_id,m.revoked_at,m.deletion_verified_at,c.state,c.checked_at
        FROM faheem_mvp.managed_copies m JOIN faheem_mvp.source_revisions r ON r.id=m.revision_id
        JOIN faheem_mvp.drive_files f ON f.id=r.file_id LEFT JOIN faheem_mvp.managed_copy_checks c
             ON c.kind='marks' AND c.reference=m.id::text
        WHERE f.scope_id=%s AND m.id>%s ORDER BY m.id LIMIT 16
    """, (scope_id, _id(after) if after else 0))
    return _listing(rows, f"{name} {scope_id}", "id")


def command(actor, text, document=None):
    name, argument = _split(text, 2)
    if document is not None:
        require(name == "/contribute", 422)
        account = identity.telegram_account(actor)
        course, rights, title = _split(argument, 3)
        year, category = None, "summary"
        if title.startswith("year="):
            year_option, category_option, title = _split(title, 3)
            require(category_option.startswith("type="), 422)
            year, category = _id(year_option[5:]), category_option[5:]
            require(1900 <= year <= 2200, 422)
        require(account and 3 <= len(title) <= 150 and len(rights) <= 100, 422)
        entry = content.submit_contribution(account, _id(course), title, _evidence(rights), document, year=year, category=category)
        return f"أُرسلت المساهمة إلى المشرف للمراجعة · /contribution_status {entry}"
    if name in _STUDENT:
        return _student_command(actor, name, argument)
    if name in {"/users", "/registration_audit", "/sources", "/source_priority", "/copies"}:
        return _admin_listing(actor, name, argument)
    if name == "/rescan":
        root, proof = _split(argument, 2)
        return "طلب إعادة المزامنة · " + operations.request_rescan(actor, root, _evidence(proof))
    if name == "/reconcile_copy":
        copy, proof = _split(argument, 2)
        operations.request_copy_check(actor, _id(copy), _evidence(proof))
        return "أُرسل طلب فحص النسخة المدارة."
    if name == "/source_root":
        _with_scope(actor, "publication")
        root, state, proof = _split(argument, 3)
        operations.set_root_active(actor, root, state, _evidence(proof))
        return "تم تحديث حالة المصدر."
    if name == "/reextract":
        ref, proof = _split(argument, 2)
        return "طلب إعادة الاستخراج · " + operations.reextract(actor, _uuid(ref), _evidence(proof))
    if name == "/retry_outbox":
        ref, proof = _split(argument, 2)
        operations.retry_outbox(actor, _uuid(ref), _evidence(proof))
        return "أُعيدت جدولة معالجة الحدث."
    if name == "/operation_evidence":
        _with_scope(actor, "operations")
        return ProcessingEvidence(_uuid(argument))
    if name == "/audit":
        role = admin_access.admin_role(actor)
        require(role and role["role"] == "super_admin", 403)
        rows = query("""
            SELECT id,action,created_at FROM faheem_mvp.security_audit WHERE id>%s ORDER BY id LIMIT 16
        """, (_id(argument) if argument else 0,))
        return _listing(rows, name, "id")
    if name == "/row_reviews":
        _with_scope(actor, "operations")
        ref, after = _split(argument, 2)
        ref = _uuid(ref)
        require(len(after) <= 50, 422)
        rows = query("""
            SELECT attempt,evidence_key,disposition,resolution FROM faheem_mvp.processing_row_evidence e
            WHERE e.job_id=%s AND attempt=(SELECT max(attempt) FROM faheem_mvp.processing_row_evidence WHERE job_id=%s)
              AND evidence_key>%s AND disposition NOT IN ('applied','unchanged','duplicate') ORDER BY evidence_key LIMIT 16
        """, (ref, ref, after))
        return _listing(rows, f"{name} {ref}", "evidence_key")
    if name == "/resolve_row":
        ref, attempt, key, resolution, evidence = _split(argument, 5)
        operations.resolve_row_review(actor, _uuid(ref), _id(attempt), key, resolution, _evidence(evidence))
        return "تم تسجيل قرار مراجعة الصف."
    if name in {"/merge_records", "/split_record"}:
        if name == "/merge_records":
            source, target, proof = _split(argument, 3)
            year = None
        else:
            source, target, year, proof = _split(argument, 4)
            year = _id(year)
        identity_repair.move_official_identity(actor, _id(source), _id(target), _evidence(proof), year=year)
        return "تم تسجيل تصحيح الهوية الأكاديمية."
    if name == "/reconcile_annual":
        source, target, year, exam, proof = _split(argument, 5)
        require(re.fullmatch(r"[0-9]{1,32}", exam), 422)
        identity_repair.move_official_identity(actor, _id(source), _id(target), _evidence(proof),
                                               year=_id(year), keep_exam=exam)
        return "تم تسجيل قرار تعارض الأرقام الامتحانية."
    if name in {"/moderation", "/review_tip", "/moderate_tip"}:
        _with_scope(actor, "content")
        if name == "/moderation":
            rows = query("""
                SELECT id,course_id,created_at,'pdf' AS kind FROM faheem_mvp.contributions WHERE state='submitted'
                UNION ALL SELECT id,course_id,updated_at,'tip' AS kind FROM faheem_mvp.study_tips WHERE state='submitted'
                ORDER BY created_at,id LIMIT 15
            """)
            return "\n".join(encoded(row) for row in rows) or "لا توجد مساهمات تنتظر المراجعة."
        if name == "/review_tip":
            tip = one("""
                SELECT title,body,rights_ref,state FROM faheem_mvp.study_tips WHERE id=%s AND state<>'draft'
            """, (_uuid(argument),))
            require(tip, 404)
            return f"{tip['title']} · {tip['state']} · {tip['rights_ref']}\n{tip['body']}"
        ref, action, evidence = _split(argument, 3)
        content.moderate_tip(actor, _uuid(ref), _evidence(evidence), action)
        return "تم تسجيل قرار المراجعة."
    if name == "/review_content":
        _with_scope(actor, "content")
        return ContributionPreview(_uuid(argument))
    if name in {"/material_reports", "/review_material_report"}:
        _with_scope(actor, "content")
        if name == "/material_reports":
            rows = query("""
                SELECT id,material_id,reason,created_at FROM faheem_mvp.material_reports
                WHERE state='submitted' AND id>%s ORDER BY id LIMIT 16
            """, (_uuid(argument) if argument else "00000000-0000-0000-0000-000000000000",))
            return _listing(rows, name, "id")
        ref, action, evidence = _split(argument, 3)
        content.resolve_material_report(actor, _uuid(ref), action, _evidence(evidence))
        return "تم تسجيل قرار مراجعة البلاغ."
    if name == "/bind":
        identity.bind(actor, argument)
        return "تم ربط حسابك."
    if name == "/register":
        if not argument:
            return "لبدء التسجيل، أرسل /register متبوعاً برقم هاتفك السوري."
        try:
            identity.begin_telegram_registration(actor, argument)
        except Rejected as error:
            if error.status != 503:
                raise
            return "تعذّر إرسال رمز التحقق الآن. حاول مجدداً لاحقاً."
        return "أرسل رمز تحقق فهيم بعد استلامه من مزوّد التحقق · /verify_phone CODE"
    if name == "/verify_phone":
        url = _account_portal("/account/telegram/register")
        try:
            code = identity.verify_telegram_registration(actor, argument)
        except Rejected as error:
            if error.code != "PHONE_PROOF_LIMIT_EXCEEDED":
                raise
            return "بلغت الحد الأقصى لمحاولات التحقق. اطلب رمزاً جديداً عبر /register."
        if not code:
            return "تعذّر التحقق من الرمز. تحقّق منه وحاول مجدداً."
        return f"تم التحقق من هاتفك. أدخل رمز إتمام التسجيل في بوابة فهيم لإنشاء حسابك وكلمة المرور.\n{url}\n{code}"
    if name == "/account_recovery":
        url = _account_portal("/account/recovery")
        if argument:
            identity.queue_recovery(argument)
        else:
            identity.queue_telegram_recovery(actor)
        return f"إذا كان الحساب مرتبطاً بتيليغرام فسيصل رمز الاستعادة إلى محادثته الخاصة. أدخل الرمز وكلمة مرور جديدة في بوابة فهيم.\n{url}"
    if name == "/account_recovery_status":
        require(not argument, 422)
        status = identity.telegram_recovery_status(actor)
        if not status:
            return "لا توجد محاولة استعادة حديثة لهذه المحادثة."
        if status["state"] == "sending":
            return "يجري إرسال رمز الاستعادة."
        if not status["usable"]:
            return "لا يوجد رمز استعادة صالح. يمكنك طلب رمز جديد عبر /account_recovery."
        if status["state"] == "unknown":
            return "تعذّر تأكيد إرسال الرمز. إذا ظهر في المحادثة فاستخدمه، أو اطلب رمزاً جديداً عبر /account_recovery."
        return "قبِل تيليغرام إرسال رمز الاستعادة. يمكنك استخدامه في بوابة فهيم."
    if name == "/claim_invite":
        _with_scope(actor, "identity")
        account, record, proof = _split(argument, 3)
        return "رمز طلب الربط · " + identity.invite_claim(actor, _id(account), _id(record), _evidence(proof))
    if name == "/confirm_year_end":
        _with_scope(actor, "policy")
        record, year, study, proof = _split(argument, 4)
        reference.confirm_year_end(_id(record), _id(year), _id(study), actor, _evidence(proof))
        return "تم تسجيل اكتمال مدخلات التقييم."
    if name in {"/policies", "/policy", "/stage_policy"}:
        _with_scope(actor, "policy")
        if name == "/policies":
            rows = query("""
                SELECT id,version,first_year,last_year,activated_at FROM faheem_mvp.academic_policies
                WHERE id>%s ORDER BY id LIMIT 16
            """, (_uuid(argument) if argument else "00000000-0000-0000-0000-000000000000",))
            return _listing(rows, name, "id")
        if name == "/policy":
            return json.dumps(academic.policy_preview(_uuid(argument)), ensure_ascii=False, default=str)
        try:
            data = json.loads(argument)
        except ValueError:
            require(False, 422, "POLICY_JSON_INVALID")
        return "تم حفظ مسودة القواعد · /policy " + academic.stage_policy(data, actor=actor)
    if name == "/carried_override":
        record, year, course, action, reason, evidence = _split(argument, 6)
        require(action in {"add", "remove"}, 422)
        academic.set_carried_override(actor, _id(record), _id(year), _id(course), action == "add", reason, _evidence(evidence))
        return "تم تسجيل التعديل وإرسال التقييم لإعادة الحساب."
    if name == "/curate":
        _with_scope(actor, "content")
        course, kind, ref, proof, message = _split(argument, 5)
        title, _, description = message.partition("|")
        return "تم اعتماد المورد · " + content.curate(actor, _id(course), kind, ref, title.strip(), _evidence(proof), description.strip())
    if name == "/curate_software":
        _with_scope(actor, "content")
        course, url, proof, fields = _split(argument, 4)
        parts = [part.strip() for part in fields.split("|", 4)]
        require(len(parts) == 5, 422)
        title, description, platform, version, requirements = parts
        return "تم اعتماد البرنامج · " + content.curate(actor, _id(course), "software", url, title, _evidence(proof),
                    description, platform=platform, version=version, requirements=requirements)
    if name == "/curated":
        course, page = _page_argument(argument)
        catalogue = content.curated_resources(actor, _id(course), page)
        states = {"visible": "ظاهر للطلاب", "hidden": "غير متاح للطلاب", "withdrawn": "مسحوب"}
        lines = [f"{item['title'][:150]} · {states[item['state']]} · {item['id']}" for item in catalogue["items"]]
        return _resource_lines(lines, catalogue, f"/curated {course}", "لا توجد موارد معتمدة لهذا المقرر.")
    if name == "/approve_excerpt":
        _with_scope(actor, "content")
        ref, proof, excerpt = _split(argument, 3)
        content.approve_excerpt(_uuid(ref), actor, _evidence(proof), excerpt)
        return "تم اعتماد المقتطف للمراجعة."
    if name in {"/guide_source", "/revoke_guide_source"}:
        material, scope, proof, section = _split(argument, 4)
        require(bool(section) == (name == "/guide_source"), 422)
        content.manage_guide_source(actor, _uuid(material), _id(scope), _evidence(proof), section=section or None)
        return "تم تحديث اعتماد مصدر مراجعة الدورة."
    if name in {"/stats", "/health", "/metrics", "/operation", "/pause", "/resume"}:
        _with_scope(actor, "operations")
        if name == "/stats":
            accounts = one("SELECT count(*) AS count FROM faheem_mvp.student_accounts")["count"]
            jobs = one("SELECT count(*) AS count FROM faheem_mvp.processing_jobs")["count"]
            return f"الحسابات المسجّلة · {accounts}\nعمليات المعالجة · {jobs}"
        if name == "/health":
            return encoded(operations.status())
        if name == "/metrics":
            metrics = operations.operational_metrics()
            metrics["request_latency_last_hour"] = metrics["request_latency_last_hour"][:10]
            return encoded(metrics)
        ref, reason = _split(argument, 2)
        ref = _uuid(ref)
        if name == "/operation":
            job = operations.operation_status(ref, include_deliveries=admin_access.allows(actor, "alerts"))
            return encoded(job) if job else "العملية غير متاحة."
        admin_access.set_operation_paused(actor, ref, name == "/pause", reason)
        return "تم تحديث العملية."
    if name == "/admin":
        ref, scopes = _split(argument, 2)
        admin_access.set_admin(actor, _id(ref), [] if scopes == "disable" else scopes.split(","))
        return "تم تحديث صلاحيات المشرف."
    if name == "/recover":
        return "تم الاسترداد." if admin_access.approve_recovery(actor, _uuid(argument)) == "applied" else "تم تسجيل الموافقة."
    if name == "/recovery_approver":
        target, status, proof = _split(argument, 3)
        require(status in {"enable", "disable"}, 422)
        admin_access.set_recovery_approver(actor, _id(target), status == "enable", _evidence(proof))
        return "تم تحديث المخوّل بالاسترداد."
    if name == "/request_recovery":
        old, replacement, proof = _split(argument, 3)
        ref = admin_access.start_recovery(actor, _id(old), _id(replacement), _evidence(proof))
        return f"طلب الاسترداد بانتظار موافقتين مستقلتين · /recover {ref}"
    if name in _EVIDENCED_ACTIONS:
        scope, action = _EVIDENCED_ACTIONS[name]
        _with_scope(actor, scope)
        ref, proof = _split(argument, 2)
        action(actor, _uuid(ref), _evidence(proof))
        return "تم تسجيل الإجراء."
    return _help(actor)
