استخدم المهارة `faheem-admin-and-drive-ops` (`.agents/skills/faheem-admin-and-drive-ops/SKILL.md`) ونفّذ بدقة تجهيز منظومة الإدارة العليا والصلاحيات وعمليات Google Drive لمشروع **فهيم (Faheem)** دون أي تخمين أو تجاوز لقواعد الأمان، اعتماداً على المعرفين الرقميين الموثّقين للمالكين:

- **المالك الأول (`@abd404404` — عبدالرحمن):** `telegram_id = 6370313507`
- **المالك الثاني (`@KhalidSinan`):** `telegram_id = 752900071`

التزم بالخطوات التالية بالترتيب:

1. **قراءة المرجعيات والتحقق من قواعد الصلاحيات والهيكلية:**
   - راجع ملفات التصميم والصلاحيات: `Faheem_Complete_Documentation_DSD_v2_0/05_Complete_DSD_v2.0/Editable_Markdown/08_Telegram_Administration.md` و`12_Security_Authorization_and_Privacy.md`، و`sprints/08-telegram-administration.md`، و`sprints/questions.md` (`U07`، `U08`، `U15`)، و`FaheemBE/project/apps/mvp/admin_access.py` و`telegram.py` و`management/commands/mvp.py`، وهجرة `migrations/0003_create_identity_and_telegram.py`.
   - راجع هيكلية وعزل Google Drive في: `FaheemBE/project/apps/mvp/drive.py` و`storage.py`، و`sprints/03-drive-and-storage.md`، و`reference_data/خريطة_كلية_الهندسة_المعلوماتية.txt`، و`reference_data/تزبيط درايف/setup_drive_folders.py`.

2. **تجهيز المالكين والأدمنين (`6370313507` و`752900071`) ودورة حياة الصلاحيات:**
   - تأكد أن جميع الجداول والواجهات تعتمد المعرف الرقمي `bigint > 0` وأدلة التوثيق المطابقة للنمط `[A-Za-z0-9_.:/-]{1,150}` (مثل `owner:abd404404:2026-12-25` و`owner:khalidsinan:2026-12-25`).
   - اعرض/نفّذ الحوكمة وفق النموذج الذي نحدده عند التنفيذ:
     - **الخيار أ (المطابق تماماً للوضع الافتراضي في `DSD-08` و`admin_access.py`):**
       - تهيئة المالك الأول (`6370313507` أو `752900071`) كـ `super_admin` عبر `python manage.py mvp bootstrap-admin <ID> <EVIDENCE>` (مع تفعيل `FAHEEM_ADMIN_BOOTSTRAP=True` مؤقتاً ثم إعادته فوراً إلى `False`).
       - منح المالك الثاني كامل النطاقات الستة المعتمدة عبر `/admin <SECOND_ID> operations,publication,policy,identity,content,alerts`.
       - تجهيز آلية تعيين مفوّضَي تعافي مستقلين (`/recovery_approver <ID> enable <EVIDENCE>`) لاستيفاء مسار الاسترداد الثنائي (`/request_recovery` و`/recover`).
     - **الخيار ب (إذا طُلب صراحةً مالكين متساويين برتبة `super_admin` معاً):**
       - تعديل `admin_access.py` و`telegram.py` و`mvp.py` بشكل منضبط مع حماية عدم إمكانية عزل أو تعطيل آخر `super_admin` نشط في النظام، وربط التغيير باختبارات PostgreSQL شاملة.
   - جهّز وتحقق بالاختبارات من كافة عمليات إدارة الأدمن المطلوبة حسب الملف المرجعي:
     - **إضافة أدمن وتعيين صلاحياته:** `/admin <TELEGRAM_ID> <SCOPES>` من النطاقات الستة (`operations`, `publication`, `policy`, `identity`, `content`, `alerts`).
     - **تعديل صلاحيات أدمن:** تحديث القائمة الذرية مع إبطال جميع أزرار `telegram_callbacks` غير المستهلكة.
     - **إيقاف صلاحيات أدمن / عزله مؤقتاً أو نهائياً:** `/admin <TELEGRAM_ID> disable` (`active=false`, `scopes=[]`) مع التحقق من منعه من التنفيذ ومن استلام تنبيهات الإدارة (`DSD-08`).
     - **مراجعة سجل التدقيق:** التحقق من تسجيل كل حركة في `admin_actions` وظهورها عبر `/audit`.

3. **تجهيز وتشغيل أدوات Google Drive (ملف مفرد + دفعات + بناء الهيكلية):**
   - التزم بالفصل التام بين **درايف الكلية (`FAHEEM_FACULTY_DRIVE_CREDENTIALS` بصلاحية `drive.readonly` فقط داخل تطبيق فهيم)** و**درايف فهيم المُدار (`FAHEEM_MANAGED_DRIVE_CREDENTIALS` + `FAHEEM_MANAGED_DRIVE_ACL`)** دون أي تداخل في الأنساب أو صلاحية الكتابة.
   - أنشئ/جهّز أداة وأوامر تشغيل نظيفة ومختبرة تدعم `--dry-run` وإعادة التشغيل الآمن (`Idempotent`) لما يلي:
     1) **بناء شجرة المجلدات الكاملة على Google Drive (`ensure-folders`)** وفق خريطة الكلية (`مواد دراسة و دورات و سلالم تصحيح و زنقة` -> السنوات -> الاختصاصات -> المقررات -> `["دورات", "زنقة", "سلالم", "سلايدات", "محاضرات", "ملحق"]`، و`علامات جامعية` -> السنة -> المقرر -> العام -> الدورة) مع فحص عدم تكرار المجلدات الموجودة مسبقاً.
     2) **إضافة/رفع ملف واحد على Google Drive (`upload-file`)** إلى المجلد المحدد مع التحقق من النوع والحجم ومعالجة التعارض (`skip | replace | new_revision`) وإرجاع `file_id` والرابط والبصمة.
     3) **إضافة/رفع عدة ملفات دفعة واحدة (`upload-batch`)** من مجلد محلي مطابق أو ملف فهرس JSON، مع إنشاء المجلدات الناقصة المسموح بها، وإعادة المحاولة عند `429/5xx`، وإنتاج تقرير مفصل (`succeeded / skipped / failed`).
     4) **ربط وفحص الجذور مع نواة فهيم:** التحقق عبر `python manage.py mvp register-roots <file> --dry-run` ثم `drive-preflight` بعد إنشاء المجلدات.

4. **التحقق والاختبار الفعلي:**
   - بعد أي تعديل برمجي، شغّل فعلياً من `FaheemBE/project`:
     - `python manage.py check`
     - `python manage.py makemigrations --check --dry-run`
     - `python manage.py test --noinput` على PostgreSQL
     - واختبارات وحدة لأداة Drive باستخدام `FakeDrive` دون لمس Drive الحقيقي إلا بوضع `--dry-run` أو اعتمادات فعلية مزوّدة.
   - اعرض بصدق: ما تم تجهيزه واختباره آلياً، وما بقي فقط على توفير ملفات اعتماد Google Drive أو تشغيل أوامر التفعيل الحية مع توكن البوت.
