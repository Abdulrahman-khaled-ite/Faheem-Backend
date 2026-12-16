# معمارية النظام والباك إند — منصة فهيم (Faheem Architecture)

**الإصدار:** v2.0 (Active Django MVP · `ADR-002 / TDR-01 / TDR-04–05`)  
**البيئة:** Django 6.1.3 · Django REST Framework · Python 3.13 · PostgreSQL 18 (`faheem_mvp`) · Redis  
**النمط الهندسي:** نواة نمطية موحدة (`apps/mvp`) + خدمات معزولة بالشبكة الخاصة (`services/`)

---

## 1. المبادئ الهندسية (Engineering Invariants)

1. **فصل الطبقات وملكية الحقيقة (`Single Source of Authority`):**
   - **النواة النشطة (`FaheemBE/project/apps/mvp/`):** تملك الهوية الأكاديمية، وقفل نطاق النشر الذري، وتطبيق Fallback للصفوف، وحفظ العلامات الرسمية في مخطط **`faheem_mvp`** عبر 45 هجرة (`0001`–`0045`).
   - **تدرج صلاحيات قاعدة البيانات (`deploy/permissions.sql`):** دور الويب `faheem_web` يملك `SELECT` فقط على `current_grades` و`publication_*` و`annual_academic_evaluations` و`academic_policies`، بينما يملك `faheem_worker` صلاحيات الكتابة المجدولة.
2. **فصل الهويات الأكاديمية (`Identity Separation`):**
   - السجل الأكاديمي الداخلي `AcademicRecord` مستقل ودائم، بينما يتجدد الرقم الامتحاني السنوي `YearlyExamIdentity` ولا تُدمج السجلات بالاعتماد على الاسم فقط.
   - ربط حساب تليغرام يتطلب تحقق الملكية وتدقيق الموافقات؛ وعمليات دمج الهوية أو التوفيق السنوي تتم عبر `identity_repair.py` بدليل معتمد.
3. **النشر الذري والصندوق الصادر (`Atomic Publication & Outbox`):**
   - ثلاثية النشر الذري هي `(المقرر + السنة الأكاديمية + الدورة الامتحانية)` مع قفل النطاق واسترجاع آمن لآخر علامات موثوقة عند وجود صفوف غير مكتملة.
   - تُسجّل أحداث ما بعد النشر والتنبيهات في `outbox_events` ضمن نفس المعاملة وتُعالج بالـ Workers عبر Redis مع مسار استعادة في PostgreSQL.
4. **عزل الخدمات المعززة (`Private Services`):**
   - **خدمة الاستخراج (`services/ingestion/`):** تحلل PDF رقمياً (`PyMuPDF`) عبر `/v1/extract` و`/v1/extract/jobs` و`/v1/validate-pdf` بتوقيع متبادل `Faheem-v1` دون أي وصول مباشر لقاعدة البيانات.
   - **خدمة الأدلة (`services/guides/`):** تنشئ أدلة المراجعة المستندة حصراً للمصادر الموثوقة عبر `/v1/guide` مع فلاتر حقن الأوامر والمعلومات الحساسة وتقييد الاقتباسات.

---

## 2. هيكلية المشروع النشطة (`FaheemBE/` · `services/` · `deploy/`)

```text
Faheem/
├── FaheemBE/project/
│   ├── manage.py
│   ├── .env.example                 # قالب متغيرات البيئة (PostgreSQL, Redis, MVP gates)
│   ├── project/
│   │   ├── settings.py              # إعدادات التشغيل وبوابات الاعتماد (Default-Off)
│   │   └── urls.py                  # تحميل apps.mvp وتعطيل المسارات الإرثية إنتاجياً
│   └── apps/
│       └── mvp/                     # النواة النشطة للإنتاج والويب والـ API وتليغرام
│           ├── academic.py          # المعدلات، الحملة، الترفيع، الترتيب، والـ Progress
│           ├── admin_access.py      # صلاحيات المشرفين، المفوّضين، والتعافي المستقل
│           ├── content.py           # مكتبة الكلية، مساهمات الطلاب، النصائح، والزنقة
│           ├── drive.py             # تكامل Google Drive المزدوج الصلاحيات (قراءة / نسخ مُدار)
│           ├── identity.py          # التسجيل، إثبات الهاتف، الادعاء، وتليغرام
│           ├── identity_repair.py   # حسم تعارضات الهوية والدمج والتوفيق السنوي
│           ├── ingestion.py         # إدارة مهام ونتائج استخراج ملفات العلامات
│           ├── operations.py        # الصندوق الصادر، الطوابير، التنبيهات، والـ Checkpoint
│           ├── parser_scope.py      # توثيق واعتماد قوالب استخراج PDF
│           ├── pilot.py             # التحقق الآلي من حالات الـ Pilot الرسمي
│           ├── publication.py       # النشر الذري للعلامات والـ Fallback وأولوية المصادر
│           ├── recovery.py          # الاستعادة الآمنة ومنع بعث الجلسات/الأكواد المجمّدة
│           ├── reference.py         # استيراد ومعاينة (--dry-run) الفهارس واللوائح
│           ├── reports.py           # توليد إشعارات وكشوف PDF العربية
│           ├── storage.py           # إدارة النسخ المدارة والمصالحة الثنائية لـ Drive
│           ├── telegram.py          # معالجة التحديثات والأوامر والـ Callbacks الموقعة
│           ├── telemetry.py         # قياسات زمن الاستجابة والمراقبة
│           ├── api_urls.py          # مسارات REST API (43 مساراً تحت /api/v1/)
│           ├── web_urls.py          # مسارات البوابة العربية (33 مساراً)
│           ├── templates/mvp/       # قوالب RTL العربية (19 قالباً)
│           ├── migrations/          # 45 هجرة PostgreSQL للمخطط faheem_mvp
│           ├── management/commands/mvp.py  # واجهة الأوامر الموحدة (scheduler/workers/ops)
│           └── tests/               # حزمة اختبارات PostgreSQL الآلية (11 وحدة / 138 اختباراً)
├── services/
│   ├── service_auth.py              # مصادقة HMAC متبادلة Faheem-v1
│   ├── ingestion/                   # خدمة استخراج وتحقق PDF المعزولة (8 اختبارات)
│   └── guides/                      # خدمة توليد أدلة الزنقة الموثقة بالمصادر (5 اختبارات)
├── deploy/
│   ├── compose.yaml                 # عزل الشبكات (public, egress, data, services)
│   ├── compose.https.yaml           # طبقة TLS عبر Nginx وتشديد الكوكيز
│   ├── compose.guide-provider.yaml  # ربط مزود النماذج لخدمة الأدلة
│   ├── permissions.sql              # فصل صلاحيات faheem_web و faheem_worker
│   ├── adopt_mvp.sql                # نقل الجداول من public إلى faheem_mvp عند الترقية
│   ├── load.js                      # سيناريو اختبار الحمل k6
│   └── acceptance/                  # فحص الحاويات check_runtime.py، وفحص الوصول a11y، والبيانات
├── sprints/                         # خطط السبرنتات S01–S13 وسجل التتبع (255 متطلباً) والأسئلة (U01–U22)
├── output/                          # تقارير التدقيق والاعتماد (Markdown + RTL PDF)
└── reference_data/                  # بيانات ومجلدات مرجعية من مرحلة الإعداد الأولى
```

---

## 3. تدفق البيانات الأساسي (Data Flow)

1. **استيراد المراجع والحسابات:**
   `mvp reference-import / roster-import / enrollment-import` (مع دعم `--dry-run`) ← تحقق النواة وتخزين البيانات المرجعية في `faheem_mvp`.
2. **مزامنة Drive واستخراج ونشر العلامات:**
   `Google Drive (Read-Only)` ← `drive.py` & `operations.py (scan)` ← طابور Redis/PG ← `services/ingestion (/v1/extract)` بتوقيع `Faheem-v1` ← `ingestion.py` & `identity_repair.py` ← معاملة النشر الذرية في `publication.py` (`current_grades` + `publication_versions`) ← حدث `outbox_events` ← إشعار تليغرام + إبطال وإعادة حساب الملخصات الأكاديمية في `academic.py`.
3. **قنوات الطالب والإدارة:**
   - **بوابة الويب العربية:** `web_urls.py` + `templates/mvp/*.html`
   - **واجهة REST API:** `api_urls.py` (`/api/v1/*`) + ملف الاختبار [Faheem_API_Collection.json](Faheem_API_Collection.json)
   - **بوت تليغرام:** `telegram.py` (Webhook موثق أو `telegram-poll` للتطوير المحلي).

---

## 4. التشغيل السريع والاختبارات (من جذر المستودع)

```powershell
# 1. تثبيت الاعتماديات وتطبيق الهجرات على PostgreSQL
python -m pip install -r FaheemBE/project/requirements.txt
cd FaheemBE/project
python manage.py migrate
python manage.py check
python manage.py test --noinput

# 2. اختبار الخدمات المصغرة المعزولة (من جذر المستودع)
python -m unittest discover -s services/ingestion -v
python -m unittest discover -s services/guides -v
```

راجع [README.md](README.md) و[deploy/README.md](deploy/README.md) لتفاصيل النشر عبر Docker Compose، وتهيئة الـ TLS، وتشغيل `mvp scheduler` و`mvp worker marks|guides` و`mvp pilot-verify`.

---

## 5. ملحق التوافق الإرثي (`LEGACY_FAHEEM_ENABLED`)

تبقى التطبيقات الستة الأولية داخل `FaheemBE/project/apps/` (`academic`, `api`, `drive_sync`, `ingestion`, `operations`, `telegram_bot`) محفوظةً للنماذج والتوافق التاريخي فقط:
- قيمتها الافتراضية `LEGACY_FAHEEM_ENABLED=False` في `project/settings.py`.
- في `project/urls.py` لا تُحمّل مسارات `admin/` أو `apps.api.urls` إلا عند تحقق الشرطين `DEBUG=True` و`LEGACY_FAHEEM_ENABLED=True` معاً، وتُرفع `ImproperlyConfigured` فوراً عند محاولة تفعيلها في الإنتاج (`DEBUG=False`).
