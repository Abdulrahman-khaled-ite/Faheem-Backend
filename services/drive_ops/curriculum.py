"""Canonical Informatics Faculty Drive folder hierarchy definitions and normalization helpers."""

import json
import re
from pathlib import Path

COURSE_SUBFOLDERS = ("دورات", "زنقة", "سلالم", "سلايدات", "محاضرات", "ملحق")
MARKS_CYCLES = ("دورة اولى", "دورة ثانية", "تكميلي")
STUDY_ROOT_NAME = "مواد دراسة و دورات و سلالم تصحيح و زنقة"
MARKS_ROOT_NAME = "علامات جامعية"

CURRICULUM = {
    "سنة اولى": {
        "عام": [
            "البرمجة 1",
            "البرمجة 2",
            "التحليل 1",
            "التحليل 2",
            "الثقافة القومية الاشتراكية",
            "الجبر الخطي",
            "الجبر العام",
            "الدارات الكهربائية و الالكترونية",
            "الفيزياء",
            "اللغة العربية",
            "انكليزي 1",
            "انكليزي 2",
            "مبادئ عمل الحواسيب",
        ]
    },
    "سنة ثانية": {
        "عام": [
            "الاتصالات الرقمية",
            "الاحتمالات و الاحصاء",
            "البرمجة 3",
            "التحليل 3",
            "التحليل العددي",
            "الخوارزميات و بنى المعطيات 1",
            "الخوارزميات و بنى المعطيات 2",
            "الدارات المنطقية",
            "انكليزي 3",
            "انكليزي 4",
            "بنيان الحواسيب 1",
            "مهارات التواصل",
        ]
    },
    "سنة ثالثة": {
        "عام": [
            "أساسيات الشبكات",
            "البيانيات",
            "الحسابات العلمية",
            "اللغات الصورية",
            "بحوث العمليات",
            "بنيان الحواسيب 2",
            "قواعد المعطيات 1",
            "لغات البرمجة",
            "مبادئ الذكاء الصنعي",
            "مشروع 1",
        ]
    },
    "سنة رابعة": {
        "برمجيات": [
            "الاقتصاد و الإدارة في مؤسسة",
            "البرمجة التفرعية",
            "التسويق",
            "المترجمات",
            "خوارزميات البحث الذكية",
            "قواعد المعطيات 2",
            "مشروع 2",
            "مشروع المترجمات",
            "نظم الوسائط المتعددة",
            "نظم تشغيل 1",
            "هندسة البرمجيات 1",
            "هندسة البرمجيات 2",
        ],
        "ذكاء": [
            "الاقتصاد و الإدارة في مؤسسة",
            "البرمجة التفرعية",
            "التسويق",
            "الحقائق الافتراضية",
            "الشبكات العصبونية",
            "المترجمات",
            "خوارزميات البحث الذكية",
            "مشروع 2",
            "نظم الوسائط المتعددة",
            "نظم تشغيل 1",
            "نظم قواعد المعرفة",
            "هندسة البرمجيات 1",
        ],
        "شبكات": [
            "الاقتصاد و الإدارة في مؤسسة",
            "البرمجة التفرعية",
            "التسويق",
            "الشبكات العصبونية",
            "برتوكولات الاتصالات الحاسوبية",
            "برمجة التطبيقات الشبكية",
            "خوارزميات البحث الذكية",
            "مشروع 2",
            "نظم التشغيل 2",
            "نظم الوسائط المتعددة",
            "نظم تشغيل 1",
            "هندسة البرمجيات 1",
        ],
    },
    "سنة خامسة": {
        "برمجيات": [
            "أمن نظم معلومات",
            "إدارة المشاريع",
            "النظم و التطبيقات الموزعة",
            "تطبيقات الانترنت",
            "قواعد المعطيات المتقدمة",
            "مشروع تخرج",
            "نظم البحث عن المعلومات",
            "هندسة البرمجيات 3",
            "هندسة نظم المعلومات",
        ],
        "ذكاء": [
            "أمن الشبكات الحاسوبية",
            "أمن نظم معلومات",
            "إدارة المشاريع",
            "استكشاف المعرفة",
            "التعلم التلقائي",
            "الرؤيا الحاسوبية",
            "الروبوتية",
            "المنطق الترجيحي و الخوارزميات الوراثية",
            "مشروع تخرج",
            "معالجة اللغات الطبيعية",
            "نظم البحث عن المعلومات",
        ],
        "شبكات": [
            "أمن الشبكات الحاسوبية",
            "أمن نظم معلومات",
            "إدارة الشبكات الحاسوبية",
            "إدارة المشاريع",
            "النظم و التطبيقات الموزعة",
            "تصميم الشبكات الحاسوبية",
            "مشروع تخرج",
            "نظم الزمن الحقيقي",
            "نمذجة و محاكاة النظم الشبكية",
        ],
    },
}


def normalize_arabic_folder(value):
    """Normalize Arabic folder names consistently with setup_drive_folders.py to prevent duplicates."""
    if not value:
        return ""
    text = value.strip()
    text = re.sub(r"[أإآ]", "ا", text)
    text = re.sub(r"ة", "ه", text)
    text = re.sub(r"ى", "ي", text)
    text = re.sub(r"(?:^|[\s\-_])ال", " ", text)
    text = re.sub(r"[\s\-_]+", "", text)
    return text.lower()


def load_curriculum(path=None):
    """Load curriculum JSON mapping if provided, else return a copy of the canonical mapping."""
    if path is None:
        return {y: {b: list(courses) for b, courses in branches.items()} for y, branches in CURRICULUM.items()}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError("CURRICULUM_JSON_INVALID")
    return data


def build_folder_paths(
    plan="study",
    *,
    curriculum=None,
    years=None,
    academic_years=None,
    cycles=MARKS_CYCLES,
    subfolders=COURSE_SUBFOLDERS,
    custom_paths=None,
    include_root_containers=False,
):
    """Return deterministic tuple-paths of Drive folders to ensure for the requested plan."""
    if plan not in {"study", "marks", "full", "custom"}:
        raise ValueError(f"Unsupported folder plan: {plan}")

    if plan == "custom":
        if not custom_paths:
            raise ValueError("CUSTOM_PATHS_REQUIRED")
        result = []
        for entry in custom_paths:
            parts = tuple(p.strip() for p in (entry.split("/") if isinstance(entry, str) else entry) if str(p).strip())
            if parts:
                result.append(parts)
        return result

    data = curriculum or CURRICULUM
    selected_norms = {normalize_arabic_folder(y) for y in years} if years else None
    paths = []

    if plan in {"study", "full"}:
        prefix = (STUDY_ROOT_NAME,) if (include_root_containers or plan == "full") else ()
        for year_name, branches in data.items():
            if selected_norms and normalize_arabic_folder(year_name) not in selected_norms:
                continue
            for branch_name, courses in branches.items():
                branch_parts = () if branch_name == "عام" else (branch_name,)
                for course in courses:
                    for leaf in subfolders:
                        paths.append(prefix + (year_name,) + branch_parts + (course, leaf))

    if plan in {"marks", "full"}:
        prefix = (MARKS_ROOT_NAME,) if (include_root_containers or plan == "full") else ()
        years_list = list(academic_years or ("2025", "2026"))
        for year_name, branches in data.items():
            if selected_norms and normalize_arabic_folder(year_name) not in selected_norms:
                continue
            seen_courses = set()
            for courses in branches.values():
                for course in courses:
                    norm_course = normalize_arabic_folder(course)
                    if norm_course in seen_courses:
                        continue
                    seen_courses.add(norm_course)
                    for cal_year in years_list:
                        for cycle in cycles:
                            paths.append(prefix + (year_name, course, str(cal_year), cycle))

    return paths
