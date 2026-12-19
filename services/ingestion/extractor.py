"""Extract a bounded digital marks document using an approved position profile."""

import hashlib
import re
import unicodedata

import pymupdf


DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
ARABIC_VARIANTS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})


def text_key(value):
    normalized = unicodedata.normalize("NFKC", value).translate(DIGITS).translate(ARABIC_VARIANTS).lower()
    return " ".join(
        "".join(char for char in normalized if char != "ـ" and unicodedata.category(char) not in ("Mn", "Cf")).split()
    )


def rectangle(values):
    if len(values) != 4 or any(type(value) not in (int, float) for value in values):
        raise ValueError("INVALID_PROFILE_RECTANGLE")
    result = pymupdf.Rect(*values)
    if result.is_empty or result.is_infinite:
        raise ValueError("INVALID_PROFILE_RECTANGLE")
    return result


def read_context(page, profile):
    fields = profile["context"]
    if set(fields) != {"course", "calendar_year", "session", "final_column"}:
        raise ValueError("INCOMPLETE_PROFILE_CONTEXT")
    clips = {key: rectangle(field["rect"]) for key, field in fields.items()}
    final_header = clips["final_column"]
    left, right = profile["columns"]["final"]
    final_header.x0 = max(final_header.x0, left)
    final_header.x1 = min(final_header.x1, right)
    if final_header.is_empty:
        return None
    observed = {key: text_key(page.get_text(clip=clip)) for key, clip in clips.items()}
    return observed if all(observed[key] and observed[key] == text_key(field["text"])
                           for key, field in fields.items()) else None


def _is_repeated_header(exam, raw_name, final, final_header, profile_headers):
    if re.fullmatch(r"[0-9]{1,32}", exam) or re.fullmatch(r"[0-9]{1,3}", final):
        return False
    if profile_headers:
        expected_exam = text_key(profile_headers.get("exam_number", ""))
        expected_name = text_key(profile_headers.get("name", ""))
        expected_final = text_key(profile_headers.get("final", ""))
        if ((not expected_exam or exam == expected_exam)
                and (not expected_name or text_key(raw_name) == expected_name)
                and (not expected_final or final == expected_final)):
            return True
    return bool(final_header and final == final_header and (exam or raw_name))


def extract_rows(page, page_number, profile, *, stats=None):
    body = rectangle(profile["body"])
    columns = profile["columns"]
    required = {"exam_number", "name", "final"}
    if not required.issubset(columns) or len(columns) > 23:
        raise ValueError("INVALID_PROFILE_COLUMNS")
    allowed = profile.get("allowed_components")
    if allowed is not None:
        if not isinstance(allowed, list) or not all(isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", k) for k in allowed):
            raise ValueError("INVALID_PROFILE_COLUMNS")
        if not (set(columns) - required).issubset(set(allowed)):
            raise ValueError("UNAPPROVED_COMPONENT_COLUMN")
    intervals = [(bounds[0], bounds[1], key) for key, bounds in columns.items()]
    intervals.sort()
    if any(not body.x0 <= left < right <= body.x1 for left, right, _ in intervals):
        raise ValueError("INVALID_PROFILE_COLUMNS")
    if any(current[1] > following[0] for current, following in zip(intervals, intervals[1:])):
        raise ValueError("OVERLAPPING_PROFILE_COLUMNS")

    height = profile["row_height"]
    row_count = round(body.height / height) if height >= 6 else 0
    if not 1 <= row_count <= 250 or abs(body.height - row_count * height) > 0.1:
        raise ValueError("INVALID_PROFILE_ROW_HEIGHT")
    words = page.get_text("words", clip=body, sort=True)
    cells = {}
    bad_rows = set()
    for x0, y0, x1, y1, value, *_ in words:
        start = int((y0 - body.y0) // height)
        end = int((y1 - body.y0 - 0.01) // height)
        if start != end:
            bad_rows.update((start, end))
            continue
        for left, right, column in intervals:
            if left <= x0 and x1 <= right:
                cells.setdefault((start, column), []).append(value)
                break
        else:
            if any(left < x1 and x0 < right for left, right, _ in intervals):
                bad_rows.add(start)

    final_header = text_key(profile.get("context", {}).get("final_column", {}).get("text", ""))
    profile_headers = profile.get("headers") if isinstance(profile.get("headers"), dict) else None
    for index in range(row_count):
        exam = text_key(" ".join(cells.get((index, "exam_number"), [])))
        raw_name = " ".join(cells.get((index, "name"), []))
        final = text_key(" ".join(cells.get((index, "final"), [])))
        if not (exam or raw_name or final or index in bad_rows):
            continue
        if index not in bad_rows and _is_repeated_header(exam, raw_name, final, final_header, profile_headers):
            if stats is not None:
                stats["repeated_headers"] += 1
            continue
        identity_readable = bool(re.fullmatch(r"[0-9]{1,32}", exam) and 1 <= len(raw_name) <= 250)
        state, mark = "unreadable", None
        if identity_readable and index not in bad_rows:
            if not final:
                state = "blank"
            elif final in profile.get("absence_labels", []):
                state = "absent"
            elif re.fullmatch(r"[0-9]{1,3}", final) and int(final) <= 100:
                state, mark = "valid", int(final)
        components = {}
        if state == "valid":
            for column in columns.keys() - required:
                value = text_key(" ".join(cells.get((index, column), [])))
                if re.fullmatch(r"[0-9]{1,3}", value) and int(value) <= 100:
                    components[column] = int(value)
        if stats is not None:
            stats["rows_total"] += 1
            stats[f"rows_{state}"] = stats.get(f"rows_{state}", 0) + 1
        yield {
            "row_ref": f"page:{page_number}/row:{index + 1}",
            "exam_number": exam if identity_readable else "", "raw_name": raw_name if identity_readable else "",
            "state": state, "mark": mark, "components": components,
        }


def _blocked(manifest, *, pages_total, pages_checked, text_layer, failure_reason):
    return {
        **manifest,
        "context_verified": False,
        "rows": [],
        "document_summary": {
            "pages_total": pages_total,
            "pages_checked": pages_checked,
            "text_layer": text_layer,
            "layout_id": None,
            "failure_reason": failure_reason,
            "rows_total": 0,
            "rows_valid": 0,
            "rows_blank": 0,
            "rows_absent": 0,
            "rows_unreadable": 0,
            "repeated_headers": 0,
        },
    }


def extract(manifest, profile, data):
    if not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != manifest["pdf_digest"]:
        raise ValueError("ARTIFACT_INTEGRITY_FAILED")
    if not isinstance(profile, dict) or profile.get("ocr") or profile.get("multi_scope"):
        raise ValueError("UNSUPPORTED_CORPUS_MODE")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        total = len(document)
        if document.is_repaired or document.is_encrypted or not 1 <= total <= 150:
            return _blocked(manifest, pages_total=total, pages_checked=0, text_layer=False,
                            failure_reason="PDF_STRUCTURE_UNSUPPORTED")
        if not any(page.get_text("words") for page in document):
            return _blocked(manifest, pages_total=total, pages_checked=0, text_layer=False,
                            failure_reason="IMAGE_ONLY_PDF_UNSUPPORTED")
        layouts = profile.get("layouts", {None: profile})
        if not isinstance(layouts, dict) or not 1 <= len(layouts) <= 8:
            raise ValueError("INVALID_PROFILE_LAYOUTS")
        if any(not isinstance(layout, dict) or layout.get("ocr") or layout.get("multi_scope") for layout in layouts.values()):
            raise ValueError("UNSUPPORTED_CORPUS_MODE")
        candidates = [(key, layout, []) for key, layout in layouts.items()]
        pages_checked = 0
        for page in document:
            if not page.get_text("words"):
                return _blocked(manifest, pages_total=total, pages_checked=pages_checked, text_layer=False,
                                failure_reason="PAGE_TEXT_LAYER_MISSING")
            pages_checked += 1
            matching = []
            for key, layout, pages in candidates:
                context = read_context(page, layout)
                if context is not None:
                    pages.append(context)
                    matching.append((key, layout, pages))
            candidates = matching
            if not candidates:
                return _blocked(manifest, pages_total=total, pages_checked=pages_checked, text_layer=True,
                                failure_reason="CONTEXT_MISMATCH")
        if len(candidates) != 1:
            return _blocked(manifest, pages_total=total, pages_checked=pages_checked, text_layer=True,
                            failure_reason="AMBIGUOUS_LAYOUT")
        layout_id, selected, pages = candidates[0]
        body_rect = rectangle(selected["body"])
        for index, page in enumerate(document, start=1):
            if page.get_images(full=True) and not page.get_text("words", clip=body_rect):
                return _blocked(manifest, pages_total=total, pages_checked=index, text_layer=False,
                                failure_reason="BODY_TEXT_LAYER_MISSING")
        stats = {"pages_total": total, "pages_checked": pages_checked, "text_layer": True,
                 "layout_id": layout_id, "failure_reason": None,
                 "rows_total": 0, "rows_valid": 0, "rows_blank": 0, "rows_absent": 0,
                 "rows_unreadable": 0, "repeated_headers": 0}
        rows = [row for number, page in enumerate(document, start=1)
                for row in extract_rows(page, number, selected, stats=stats)]
        if not rows:
            return _blocked(manifest, pages_total=total, pages_checked=pages_checked, text_layer=True,
                            failure_reason="NO_ROWS_EXTRACTED")
        if len(rows) > 20000:
            raise ValueError("TOO_MANY_ROWS")
        selection = {"layout_id": layout_id} if layout_id is not None else {}
        return {**manifest, **selection, "context_verified": True, "page_context": pages,
                "document_summary": stats, "rows": rows}


def validate_teaching_pdf(expected_digest, data):
    if not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != expected_digest:
        raise ValueError("ARTIFACT_INTEGRITY_FAILED")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if (document.is_repaired or document.is_encrypted or not 1 <= len(document) <= 800
                or document.xref_length() > 50_000 or document.embfile_count()):
            raise ValueError("TEACHING_PDF_UNSAFE")
        for reference in range(1, document.xref_length()):
            if document.xref_get_key(reference, "S")[1] in {"/JavaScript", "/Launch", "/GoToE", "/RichMediaExecute"}:
                raise ValueError("TEACHING_PDF_ACTIVE_CONTENT")
            if document.xref_get_key(reference, "Type")[1] in {"/EmbeddedFile", "/Filespec"}:
                raise ValueError("TEACHING_PDF_ACTIVE_CONTENT")
        for page in document:
            if page.rect.is_empty or page.rect.is_infinite:
                raise ValueError("TEACHING_PDF_PAGE_INVALID")
    return {"pdf_digest": expected_digest, "safe": True}
