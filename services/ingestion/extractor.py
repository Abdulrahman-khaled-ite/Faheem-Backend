"""Extract a bounded digital marks document using an approved position profile."""

import hashlib
import re
import unicodedata

import pymupdf


DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def text_key(value):
    return " ".join(
        "".join(char for char in unicodedata.normalize("NFKC", value).translate(DIGITS)
                if unicodedata.category(char) not in ("Mn", "Cf")).split()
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


def extract_rows(page, page_number, profile):
    body = rectangle(profile["body"])
    columns = profile["columns"]
    required = {"exam_number", "name", "final"}
    if not required.issubset(columns) or len(columns) > 23:
        raise ValueError("INVALID_PROFILE_COLUMNS")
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

    for index in range(row_count):
        exam = text_key(" ".join(cells.get((index, "exam_number"), [])))
        raw_name = " ".join(cells.get((index, "name"), []))
        final = text_key(" ".join(cells.get((index, "final"), [])))
        if not (exam or raw_name or final or index in bad_rows):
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
        yield {
            "row_ref": f"page:{page_number}/row:{index + 1}",
            "exam_number": exam if identity_readable else "", "raw_name": raw_name if identity_readable else "",
            "state": state, "mark": mark, "components": components,
        }


def extract(manifest, profile, data):
    if not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != manifest["pdf_digest"]:
        raise ValueError("ARTIFACT_INTEGRITY_FAILED")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if document.is_repaired or document.is_encrypted or not 1 <= len(document) <= 150:
            return {**manifest, "context_verified": False, "rows": []}
        layouts = profile.get("layouts", {None: profile})
        if not isinstance(layouts, dict) or not 1 <= len(layouts) <= 8:
            raise ValueError("INVALID_PROFILE_LAYOUTS")
        candidates = [(key, layout, []) for key, layout in layouts.items()]
        for page in document:
            matching = []
            for key, layout, pages in candidates:
                context = read_context(page, layout)
                if context is not None:
                    pages.append(context)
                    matching.append((key, layout, pages))
            candidates = matching
            if not candidates:
                return {**manifest, "context_verified": False, "rows": []}
        if len(candidates) != 1:
            return {**manifest, "context_verified": False, "rows": []}
        layout_id, selected, pages = candidates[0]
        rows = [row for number, page in enumerate(document, start=1) for row in extract_rows(page, number, selected)]
        if len(rows) > 20000:
            raise ValueError("TOO_MANY_ROWS")
        selection = {"layout_id": layout_id} if layout_id is not None else {}
        return {**manifest, **selection, "context_verified": True, "page_context": pages, "rows": rows}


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
