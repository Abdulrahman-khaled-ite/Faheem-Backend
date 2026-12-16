اقرأ بعناية تقرير التدقيق المرجعي المحدّث `output/Faheem-Full-Verification-Audit.md` (ومرفقه `output/pdf/Faheem-Full-Verification-Audit.pdf`)، ثم قارنه بمواصفات المشروع المعتمدة (`Faheem_Complete_Documentation_DSD_v2_0/05_Complete_DSD_v2.0/Editable_Markdown/` و`sprints/traceability.csv` و`sprints/verification.md` و`sprints/questions.md` و`deploy/acceptance/features.json`)، وابدأ فوراً بمعالجة وإكمال **كافة النواقص والفجوات والملاحظات التنظيمية** المذكورة فيه بأعلى احترافية حتى تكتمل بنسبة 100% دون توقف مبكر.

التزم بالمنهجية الصارمة التالية بالترتيب:

1. **إغلاق كل الفجوات البرمجية والتكاملية والاختبارية القابلة للتنفيذ محلياً:**
   - راجع أي متطلب أو ميزة مصنّفة جزئياً، أو أي تباين متبقٍ بين قنوات Web (`apps/mvp/web_urls.py`) وREST API (`apps/mvp/api_urls.py`) وبوت تليغرام (`apps/mvp/telegram.py`) وأوامر الإدارة (`apps/mvp/management/commands/mvp.py`) والخدمات المعزولة (`services/ingestion/`, `services/guides/`).
   - تأكد من عدم وجود أي `TODO` أو Placeholder أو مسار معطّل غير مبرر، وأضف اختبارات PostgreSQL آلية حقيقية لأي تحسين أو إصلاح تُجريه.
   - تحقّق من جاهزية عقود التزويد والتشغيل الخارجي (`reference-import`, `roster-import`, `enrollment-import`, `register-profile`, `bootstrap-admin`, `pilot-verify`, `.env.example`, `deploy/compose*.yaml`, `deploy/permissions.sql`, `.github/workflows/mvp-core.yml`).

2. **معالجة التنظيم ونظافة المستودع والجاهزية للنشر على Git:**
   - وحّد ملفات التوثيق المعماري في الجذر (`ARCHITECTURE.md` و`SYSTEM_ARCHITECTURE_AND_APPS.md` و`README.md`) بحيث تعكس بالكامل بنية الإنتاج النشطة (`apps/mvp/` + `faheem_mvp` + `services/` + `deploy/`) دون تضارب بين مقدمة الملفات وملحقاتها، مع توثيق وضع التطبيقات الإرثية المعطّلة (`LEGACY_FAHEEM_ENABLED`).
   - نظّم الملفات والمجلدات المرجعية المتعقبة في الجذر (مثل `تزبيط درايف/`، `جداول_المواد_درايف/`، `link.txt`، `name project.txt`، `خريطة_كلية_الهندسة_المعلوماتية.txt`) وفق بنية نظيفة ومفهومة (مثلاً نقلها إلى مسار مرجعي منظم أو فهرستها بوضوح مع الحفاظ على عمل أي مراجع مرتبطة بها إن وجدت، والتحقق من عدم كشف أي أسرار في الملفات المتعقبة بـ Git).
   - راجع `git status` وتأكد أن كافة الملفات المعدّلة والهجرات (`migrations/0001..0045+`) و`Faheem_API_Collection.json` مرتبة ومتسقة وجاهزة لـ `git commit` (نفّذ `commit` فقط إذا طلب المستخدم أو جهّز حزمة العمل نظيفة ومفحوصة بالكامل).

3. **قاعدة النزاهة والصدق مع البوابات الخارجية (`U01`–`U22`):**
   - يُمنع منعاً باتاً اختلاق أي قرار أكاديمي، أو بيانات اعتماد/حسابات Google Drive حية، أو مزوّد هاتف سوري، أو ملفات PDF رسمية للكلية، أو نتائج حمل VPS غير منفذة.
   - أنجز كل ما يمكن إكماله برمجياً وهندسياً وتنظيمياً واختبارياً أولاً، وفي حال احتجت لتزويد خارجي حقيقي لإغلاق إحدى بوابات `U01`–`U22` (في `sprints/questions.md`) أو تشغيل Docker/VPS، اجمع النواقص الخارجية الحقيقية فقط في قائمة واضحة ومحددة.

4. **التحقق النهائي وإعادة توليد تقرير الـ PDF بعد الإكمال:**
   - بعد آخر تعديل، شغّل فعلياً من نسخة العمل النهائية:
     - `python manage.py check`
     - `python manage.py makemigrations --check --dry-run`
     - `python manage.py test --noinput` على PostgreSQL
     - `python -m unittest discover -s services/ingestion -v`
     - `python -m unittest discover -s services/guides -v`
     - و`python deploy/acceptance/check_runtime.py` إن كان Docker متاحاً.
   - استخدم المهارة `faheem-full-verification-pdf` (`.agents/skills/faheem-full-verification-pdf/SKILL.md`) لإعادة توليد تقرير التحقق المحدّث في `output/Faheem-Full-Verification-Audit.md` و`output/pdf/Faheem-Full-Verification-Audit.pdf` بعد آخر تعديل، واعرض ملخصاً صادقاً بما أُغلق بالكامل وما بقي فقط على التزويد الخارجي مع روابط قابلة للنقر.
