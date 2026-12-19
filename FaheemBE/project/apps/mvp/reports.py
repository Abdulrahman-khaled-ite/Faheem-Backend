import logging
from uuid import uuid4

from django.db import transaction

from .support import Rejected, config, digest, encoded, execute, insert, one, query, recovery_held, require


LOG = logging.getLogger(__name__)


def report_labels():
    """Return configured U14 notice/transcript Arabic labels with safe fallbacks."""
    return {
        "institution": (config("report_institution_label") or "فهيم · كلية الهندسة المعلوماتية")[:120],
        "notice": (config("report_notice_label") or "إشعار نتيجة")[:80],
        "transcript": (config("report_transcript_label") or "كشف العلامات")[:80],
        "footnote": (
            config("report_footnote_label")
            or "وثيقة إلكترونية صادرة عن منصة فهيم استناداً إلى المنشورات الرسمية المعتمدة."
        )[:240],
    }


def accessibility_matrix():
    """Return the U14 expected Arabic RTL, browser, PDF, and assistive-technology matrix."""
    return {
        "locale": "ar-SY",
        "direction": "rtl",
        "viewports": [320, 360, 768, 1280],
        "wcag_tags": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"],
        "browsers": ["chromium-desktop", "chromium-mobile", "firefox-desktop"],
        "assistive_technologies": ["nvda-ar", "voiceover-ar"],
        "routes": [
            "/", "/record-search", "/library", "/library/software", "/rankings",
            "/rankings?scope=study_year&study_year=1", "/rankings?scope=course",
            "/report", "/account/recovery", "/account/telegram/register",
            "/account/register", "/contributions", "/study-tips",
        ],
        "pdf_requirements": [
            "embedded_arabic_fonts", "arabic_ligatures", "rtl_table_order",
            "bdi_numeric_isolation", "searchable_text_layer", "page_break_integrity",
        ],
    }


@transaction.atomic
def request_report(account, scope=None):
    from .web_urls import report_data

    require(config("pdf_renderer") and config("telegram_token"), 503)
    one("SELECT id FROM faheem_mvp.student_accounts WHERE id=%s FOR UPDATE", (account,))
    binding = one("SELECT telegram_id FROM faheem_mvp.telegram_bindings WHERE account_id=%s", (account,))
    require(binding, 409, "TELEGRAM_BINDING_REQUIRED")
    report_data(account, scope)
    count = one("""
        SELECT count(*) AS count FROM faheem_mvp.student_reports WHERE account_id=%s AND requested_at>now()-interval '1 hour'
    """, (account,))["count"]
    require(count < 5, 429)
    return insert("student_reports", {"id": uuid4(), "account_id": account, "scope_id": scope,
                  "target_chat": binding["telegram_id"], "state": "queued"}, returning="id")


def report_status(account, report_id):
    row = one("""
        SELECT id,scope_id,state,requested_at,updated_at FROM faheem_mvp.student_reports WHERE account_id=%s AND id=%s
    """, (account, report_id))
    require(row, 404)
    return row


@transaction.atomic
def _claim_report():
    job = one("""
        SELECT * FROM faheem_mvp.student_reports WHERE state='queued' ORDER BY requested_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
    """)
    if job:
        execute("UPDATE faheem_mvp.student_reports SET state='rendering',attempts=attempts+1,updated_at=now() WHERE id=%s",
                (job["id"],))
    return job


def _finish(job, before, after):
    execute("""
        UPDATE faheem_mvp.student_reports SET state=%s,updated_at=now()
        WHERE id=%s AND state=%s AND attempts=%s
    """, (after, job["id"], before, job["attempts"] + 1))


def _run_report(job, send):
    from .web_urls import render_pdf, report_data, report_html

    account, scope = job["account_id"], job["scope_id"]
    try:
        data = report_data(account, scope)
        body = render_pdf(report_html(data, single=scope is not None))
        current = report_data(account, scope)
        if digest(encoded(data)) != digest(encoded(current)):
            return _finish(job, "rendering", "queued" if job["attempts"] < 2 else "failed")
    except Rejected:
        return _finish(job, "rendering", "failed")
    if recovery_held():
        return _finish(job, "rendering", "queued")
    claimed = execute("""
        UPDATE faheem_mvp.student_reports q SET state='sending',updated_at=now()
        WHERE q.id=%s AND q.state='rendering' AND q.attempts=%s AND EXISTS (
            SELECT 1 FROM faheem_mvp.telegram_bindings b WHERE b.account_id=q.account_id AND b.telegram_id=q.target_chat
        )
    """, (job["id"], job["attempts"] + 1))
    if not claimed:
        return _finish(job, "rendering", "failed")
    try:
        outcome = send(job["target_chat"], body)
    except Exception:
        outcome = "unknown"
        LOG.warning("Telegram report delivery unknown for %s", job["id"])
    _finish(job, "sending", outcome if outcome in {"sent", "failed", "unknown"} else "unknown")


def process_reports(send):
    if recovery_held():
        return
    execute("""
        UPDATE faheem_mvp.student_reports SET state=CASE WHEN state='sending' THEN 'unknown'
          WHEN attempts<3 THEN 'queued' ELSE 'failed' END,updated_at=now()
        WHERE state IN ('rendering','sending') AND updated_at<now()-interval '5 minutes'
    """)
    for _ in range(5):
        job = _claim_report()
        if not job:
            break
        _run_report(job, send)
