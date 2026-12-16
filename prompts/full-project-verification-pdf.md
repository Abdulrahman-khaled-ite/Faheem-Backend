استخدم المهارة `faheem-full-verification-pdf` (`.agents/skills/faheem-full-verification-pdf/SKILL.md`) ونفّذ تدقيقاً شاملاً وصارماً لكامل مشروع **فهيم (Faheem)** وفق المنهجية التالية دون أي تخمين أو تعميم:

1. **قراءة المراجع والمواصفات المعتمدة بدقة:**
   - راجع وثائق التصميم `Faheem_Complete_Documentation_DSD_v2_0/05_Complete_DSD_v2.0/Editable_Markdown/` وخطط السبرنتات `sprints/backlog.md` و`sprints/01-*.md`..`13-*.md` و`sprints/verification.md` و`sprints/acceptance-and-decisions.md`.
   - افحص سجل التتبع الكامل `sprints/traceability.csv` (255 متطلباً)، وسجل التوافق التاريخي `sprints/historical-crosswalk.csv` (85 بنداً)، وفهرس المزايا `deploy/acceptance/features.json` (40 ميزة / 13 سبرنت)، وقائمة البوابات المعلقة `sprints/questions.md` (`U01`–`U22`)، وقارنها بتقرير التدقيق المرجعي السابق `output/Faheem-Backend-Requirements-Audit.md`.

2. **فحص التنظيم الفعلي للكود والبنية (Codebase & Hygiene Check):**
   - افحص حالة المستودع (`git status --short` و`git ls-files`) للتأكد من نظافة التنظيم: ما هو الكود النشط في `FaheemBE/project/apps/mvp/` و`services/` و`deploy/` مقابل التطبيقات القديمة المعطّلة (`LEGACY_FAHEEM_ENABLED`) أو الملفات المرجعية في الجذر أو التعديلات غير المرفوعة (`uncommitted`).
   - تحقق من حدود الصلاحيات والأمان والهندسة (`settings.py`, `urls.py`, `deploy/compose.yaml`, `deploy/permissions.sql`, الهجرات `migrations/0001..0045+`).

3. **تشغيل الاختبارات والتحقق الفعلي على PostgreSQL والخدمات:**
   - تأكد من جاهزية PostgreSQL وشغّل فعلياً من نسخة العمل الحالية:
     - `python manage.py check`
     - `python manage.py makemigrations --check --dry-run`
     - `python manage.py test --noinput` على PostgreSQL
     - `python -m unittest discover -s services/ingestion -v`
     - `python -m unittest discover -s services/guides -v`
   - اذكر صراحةً أي أداة خارجية لم تُشغَّل في البيئة المحلية (مثل Docker Compose الكامل أو k6 أو مزود الهاتف أو Drive الحقيقي).

4. **التصنيف الصادق لكل ميزة ومتطلب وبوابة:**
   - صنّف كل عنصر إلى واحدة من 4 حالات واضحة بدقة:
     1) **منفذ بالكامل ومختبر آلياً** (مع ذكر اسم الملف/الدالة والاختبار المثبت)
     2) **منفذ برمجياً ومقيّد ببوابة خارجية (`U01`–`U22`)** (مع ذكر رقم البوابة `Uxx` وما نُفّذ برمجياً محلياً بالمحاكاة)
     3) **منفذ جزئياً** (مع تحديد الفجوة البرمجية الفعلية إن وُجدت)
     4) **ناقص / غير منفذ**
   - راجع بشكل خاص المتطلبات الـ12 التي كانت مفقودة في تقرير 30 تشرين الثاني وأثبت حالتها الحالية بالدليل المرجعي من الكود.

5. **إنتاج تقرير PDF عربي احترافي منسّق (RTL) ومصادره:**
   - أنشئ التقرير الكامل بصيغة Markdown في `output/Faheem-Full-Verification-Audit.md` ثم صيغة **PDF عربي منسّق RTL** في `output/pdf/Faheem-Full-Verification-Audit.pdf` يتضمن:
     - ملخصاً تنفيذياً ومقارنة كمية بين حالة 30 تشرين الثاني والحالة الحالية بعد S01–S13.
     - تقييم تنظيم الملفات والمستودع وما يجب تنظيفه أو عمل Commit له قبل التسليم/الرفع على Git.
     - جدول السبرنتات (`S01`–`S13`) والمزايا الـ40 (`F01`–`F40`) وملخص التوافق التاريخي (`85` بنداً).
     - جدولاً كاملاً لجميع المتطلبات الـ255 (`requirement_id`، الوصف، الميزة/السبرنت، الحالة، الدليل الفعلي من الكود والاختبار، والبوابة الخارجية إن وُجدت).
     - جدول البوابات الخارجية `U01`–`U22` ونتائج الاختبارات الفعلية الأخيرة.
   - تحقّق من سلامة ملف الـPDF الناتج وعدد صفحاته ومظهره البصري قبل تقديمه مع روابط قابلة للنقر.
