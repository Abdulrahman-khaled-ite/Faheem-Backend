# المعمارية الشاملة وتطبيقات النظام — منصة "فهيم" (System Architecture & Apps Reference)

**الإصدار:** v2.0 · Django MVP Production Architecture (`ADR-002 / TDR-01 / TDR-04–05`)  
**المنصة:** فهيم (Faheem) — منظومة إدارة المحتوى التعليمي والعلامات الرسمية بكلية الهندسة المعلوماتية، جامعة دمشق  
**البيئة النشطة:** Django 6.1.3 · Python 3.13 · PostgreSQL 18 (`faheem_mvp`) · Redis · Nginx  

---

## 1. خريطة المكونات النشطة في الـ MVP (`apps/mvp` + `services/` + `deploy/`)

تعتمد بيئة التشغيل والإنتاج الفعلية نواة **`FaheemBE/project/apps/mvp/`** معزولةً فوق مخطط PostgreSQL المخصص **`faheem_mvp`**، وخدمتين جانبيتين معزولتين بالشبكة الخاصة في **`services/`**، وحزمة تشغيل ونشر في **`deploy/`**.

```mermaid
flowchart LR
    Nginx[Nginx Reverse Proxy<br/>deploy/nginx.routes.conf] --> Web[Django Core: apps/mvp<br/>api_urls.py + web_urls.py]
    Web --> PG[(PostgreSQL 18<br/>Schema: faheem_mvp<br/>Roles: faheem_web / faheem_worker)]
    Web --> Redis[(Redis Queues + PG Fallback)]
    Worker[MVP Scheduler & Workers<br/>manage.py mvp worker marks / guides] --> PG
    Worker --> Redis
    Worker -->|Mutual HMAC Faheem-v1| Ing[services/ingestion<br/>/v1/extract & /v1/validate-pdf]
    Worker -->|Mutual HMAC Faheem-v1| Guide[services/guides<br/>/v1/guide v1.0 & v2.0]
    Worker -->|Dual ServiceAccount| Drive[Google Drive API]
    Web -->|Webhook / Poll| TG[Telegram Bot API]
```

### توزيع المسؤوليات داخل النواة والخدمات

1. **نواة المجال في `FaheemBE/project/apps/mvp/`:**
   - **النطاق الأكاديمي والمرجعي:** `reference.py` (`preview_catalogue`, `preview_roster`, `preview_enrollments` المرتبطة بخيار `--dry-run`)، `academic.py` (المعدلات، المساعدة، الحملة، الترتيب، التدرج السنوي `progress_series`)، `publication.py` (النشر الذري، الـ Fallback، أولوية المصادر)، `ingestion.py`، و`parser_scope.py`.
   - **الهوية والتعافي والتليغرام:** `identity.py` (إثبات الهاتف، الحسابات، الادعاءات)، `identity_repair.py`، `recovery.py`، `admin_access.py`، و`telegram.py`.
   - **التكامل مع Drive والمحتوى والتقارير:** `drive.py` (حساب قراءة للكلية وحساب إدارة مستقل للنسخ)، `storage.py` (`reconcile_copies`, `replace_copy`)، `content.py` (المكتبة، المساهمات، النصائح، البرمجيات، الزنقة)، `reports.py`، `operations.py`، و`pilot.py`.
   - **نقاط الدخول وواجهات التفاعل:** `api_urls.py` (`43` مسار REST)، `web_urls.py` (`33` مسار ويب)، `templates/mvp/` (`19` قالب RTL)، و`management/commands/mvp.py` (أوامر `scheduler`, `worker`, `scan`, `rescan`, `reconcile-copies`, `reference-import`, `roster-import`, `enrollment-import`, `pilot-verify`, `checkpoint`, `recovery-prepare`, `status`, `metrics`).
2. **الخدمات المصغرة المعزولة (`services/`):**
   - `services/service_auth.py`: مصادقة وتوقيع استجابة متبادل `Faheem-v1`.
   - `services/ingestion/`: خدمة استخراج PDF الرقمي والتحقق التعليمي عبر `/v1/extract` و`/v1/extract/jobs` و`/v1/validate-pdf`.
   - `services/guides/`: خدمة إعداد أدلة الزنقة المعتمدة على الاقتباسات الموثوقة عبر `/v1/guide`.
3. **حزمة النشر والصلاحيات والقبول (`deploy/`):**
   - عزل الشبكات والحاويات في `deploy/compose.yaml` وطبقة HTTPS في `deploy/compose.https.yaml`.
   - تقسيم صلاحيات قاعدة البيانات في `deploy/permissions.sql` (`faheem_web` للقراءة على الجداول الرسمية مقابل `faheem_worker` للمعالجة) مع ترقية الجداول في `deploy/adopt_mvp.sql` وسكربتات الفحص في `deploy/acceptance/`.

---

## 2. رحلات الاستخدام الأساسية (Core Flows)

### أ. رحلة الطالب عبر البوابة والـ API وتليغرام
1. التثبت من رقم الهاتف عبر بوابة التحقق المعتمدة وإتمام التسجيل الذري أو ربط السجل الأكاديمي (`/register` و`/verify_phone` أو مسار الويب/API).
2. استعراض العلامات الرسمية والنتائج المعلّقة، والبحث الخاص في السجل، ومتابعة التدرج الأكاديمي وكشوف PDF العربية (`/report`).
3. تصفح مكتبة المحاضرات والأرشيف ودليل البرمجيات والزنقة، أو طلب دليل مراجعة مدعوم بالمصادر ورفع مساهمات ونصائح دراسية خاضعة للإشراف.

### ب. مسار استخراج ونشر العلامات والرقابة الإدارية
```text
Google Drive (Read-Only Faculty Root)
      ↓ (mvp scan / rescan)
SourceMetadataObservation & Snapshot
      ↓ (Redis Queue + PG Fallback -> services/ingestion)
Signed Job & Approved Layout Extraction (/v1/extract)
      ↓ (ingestion.py + identity_repair.py)
Atomic Publication Transaction in publication.py (current_grades + fallback + evidence)
      ↓ (Same Transaction)
outbox_events -> Telegram Admin/Student Alerts + Batched Academic Re-evaluation
```

---

## 3. ضمانات الأمان والعزل والاختبارات

- **حماية الأسرار وحدود الشبكة:** حاويات `postgres` و`redis` في شبكة `data` الداخلية، وحاويات `ingestion` و`guides` في شبكة `services` الداخلية بنظام ملفات للقراءة فقط (`read_only: true`).
- **فحص التغطية الآلي:** يغطي التطبيق النشط `138` اختباراً على PostgreSQL في `apps/mvp/tests/`، و`8` اختبارات في `services/ingestion/`، و`5` اختبارات في `services/guides/`، إضافةً إلى فحص CI الآلي في `.github/workflows/mvp-core.yml`.

---

## 4. ملحق التطبيقات الإرثية والمرجعية (`LEGACY_FAHEEM_ENABLED`)

تتضمن شجرة `FaheemBE/project/apps/` ستة تطبيقات موروثة من المرحلة الأولى (`academic`, `api`, `drive_sync`, `ingestion`, `operations`, `telegram_bot`) وبيانات مرجعية في `reference_data/`:
- **التعطيل التلقائي:** في `project/settings.py` تكون قيمة `LEGACY_FAHEEM_ENABLED=False` افتراضياً، وفي `project/urls.py` تُمنع `admin/` و`apps.api.urls` خارج التطوير المحلي وتُرفع `ImproperlyConfigured` في وضع الإنتاج (`DEBUG=False`).
- **عدم التداخل:** مسارات الويب والـ API وأوامر الـ CLI الفعلية للإنتاج تعتمد حصراً على `apps.mvp` و`services/`.
