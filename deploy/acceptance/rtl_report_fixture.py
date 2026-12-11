import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import django


def main():
    project = Path(__file__).resolve().parents[2] / "FaheemBE" / "project"
    if project.is_dir():
        sys.path.insert(0, str(project))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")
    django.setup()

    from apps.mvp.web_urls import render_pdf, report_html

    report = {
        "record": {"official_name": "طالب تجريبي"},
        "attempts": [{"course": "الخوارزميات", "academic_year": "2025-2026",
                      "session": "الدورة الأولى", "final_mark": 75, "publication_version": 2,
                      "result_published_at": datetime(2026, 11, 30, tzinfo=timezone.utc)}],
        "evaluation": {"result": {"cumulative": "75.00"}},
        "progress": [
            {"year": "2024-2025", "mean": "62.50", "lowest": 45, "highest": 80, "courses": 2},
            {"year": "2025-2026", "mean": "75.00", "lowest": 75, "highest": 75, "courses": 1},
        ],
    }
    sys.stdout.buffer.write(render_pdf(report_html(report)))


if __name__ == "__main__":
    main()
