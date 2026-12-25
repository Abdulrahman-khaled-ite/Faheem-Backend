# دليل التسليم النهائي للفريق — ما تبقّى من مهام خارجية وتشغيلية على السيرفر (`U01`–`U22`)

> **تاريخ التحديث:** `2026-12-19` | **حالة المستودع المرفوع على GitHub:** التنفيذ البرمجي المحلي مكتمل بنسبة **100%** (`0` نواقص، `0` فجوات جزئية) · **`166 / 166`** اختبار Django على PostgreSQL 18 + **`19 / 19`** اختبارات الخدمات المصغرة الـ4.  
> **المرجع التفصيلي الكامل:** `output/Faheem-Full-Verification-Audit.md` ونسخته المنسّقة `output/pdf/Faheem-Full-Verification-Audit.pdf` (`49` صفحة).

---

## 1. الخلاصة السريعة للشريك (الوضع الحالي الفعلي)

1. **كل العمل البرمجي، وقواعد البيانات، والواجهات، والأمان، والخدمات المصغّرة الـ4 جاهز ومختبر بالكامل محلياً:**
   - **النواة النشطة:** `FaheemBE/project/apps/mvp/` مع `49` هجرة قاعدة بيانات PostgreSQL (`0001`–`0049`) بلا أي انحراف، و`47` مسار REST API، و`35` مسار ويب، و`19` قالب HTML عربي RTL، ومنظومة تليغرام الكاملة.
   - **الخدمات المصغرة المعزولة الـ4:**
     - `services/ingestion/` — استخراج علامات PDF الرقمية والتحقق الصارم (`9 / 9` اختبارات ناجحة).
     - `services/guides/` — توليد أدلة المراجعة المقيّدة بالاقتباسات (`5 / 5` اختبارات ناجحة).
     - `services/phone_verifier/` — خدمة إثبات ملكية رقم الهاتف السوري (`3 / 3` اختبارات ناجحة) + `deploy/compose.phone-verifier.yaml`.
     - `services/scanner/` — بوابة فحص الملفات المرتبطة بـ ClamAV (`2 / 2` اختبارات ناجحة) + `deploy/compose.scanner.yaml`.
   - **إغلاق جميع البنود الـ12 السابقة:** تم إنجاز `FHM-FR-DRV-12`, `FHM-FR-WCH-12`, `FHM-FR-ADM-12`, `FHM-FR-IDN-04`, `FR-IDN-01`, `FR-IDN-03`, `FR-REC-10`, `FR-REC-12`, `FR-DOC-03`, `FR-ADM-04`, `FR-ADM-05`, `FR-COM-04` بالكامل مع اختبارات PostgreSQL آلية مخصّصة لكل منها.

2. **الذي تبقّى عليك عمله خارج الكود (لا يمكن أتمتته محلياً دون سيرفر وبيانات الكلية الحية):**
   كل النقاط التالية تقع ضمن **التشغيل على السيرفر (VPS/Docker) + التزويد الرسمي بالبيانات والاعتمادات والقرارات (`U01`–`U22`)**.

---

## 2. قائمة المهام العملية المطلوبة منك بالترتيب

### المرحلة الأولى — تشغيل السيرفر والحاويات والتحقق البيئي (`U14`, `U17`, `U20`)
1. **تشغيل منظومة Docker Compose كاملة (مع ClamAV وPhone Verifier):**
   ```bash
   docker compose -f deploy/compose.yaml -f deploy/compose.scanner.yaml -f deploy/compose.phone-verifier.yaml up -d --build
   python deploy/acceptance/check_runtime.py
   ```
   *(ملاحظة: تعذّر تشغيل Docker و`k6` و`WeasyPrint` على جهاز Windows المحلي لعدم تثبيتها هناك، لذا يجب تشغيلها والتحقق منها على خادم Linux/Docker الفعلي.)*
2. **فحص تصيير PDF الحقيقي (`WeasyPrint`) وقابلية الوصول العربية (`U14`):**
   ```bash
   python deploy/acceptance/rtl_report_fixture.py > /tmp/sample-rtl.pdf
   node deploy/acceptance/portal_accessibility.cjs
   ```
   - مراجعة النص المستخرج والخطوط واتجاه RTL في `/tmp/sample-rtl.pdf`.
   - إجراء فحص قارئ الشاشة العربي البشري (`NVDA` / `VoiceOver`) وفق مصفوفة `deploy/acceptance/u14_accessibility_matrix.json`.

---

### المرحلة الثانية — تزويد مفاتيح الاتصال والخدمات الخارجية الحية (`U04`, `U07`, `U08`, `U15`, `U18`)
اضبط القيم الفعلية في ملف `.env` الإنتاجي ومجلد `deploy/secrets/` (دون رفع أي سر على Git):

1. **بوت تليغرام والأمان الإداري (`U15` / `F30`):**
   - تعبئة `TELEGRAM_BOT_TOKEN` و`TELEGRAM_WEBHOOK_SECRET` و`MVP_PUBLIC_URL` (عبر HTTPS).
   - تسجيل الـ Webhook: `python manage.py mvp telegram-webhook register` (ثم التحقق بـ `status`).
   - تعيين المالكين الأساسيين (`@abd404404` = `6370313507` و`@KhalidSinan` = `752900071`) مباشرة عبر الملف الجاهز `deploy/admins/owners.json` (مع تفعيل `FAHEEM_ADMIN_BOOTSTRAP=True` مؤقتاً ثم إعادته إلى `False`):
     ```bash
     python manage.py mvp bootstrap-owners ../../deploy/admins/owners.json --dry-run
     python manage.py mvp bootstrap-owners ../../deploy/admins/owners.json
     python manage.py mvp admin-status
     ```
     ثم إضافة مفوّضين مستقلين عبر أمر تليغرام `/recovery_approver <TELEGRAM_ID> enable <EVIDENCE>`.
2. **مزود إثبات الهاتف السوري المجاني (`U04`):**
   - ربط مزوّد SMS العكسي أو الشريحة المعتمدة بخدمة `services/phone_verifier/` عبر متغيرات `compose.phone-verifier.yaml` (`PHONE_VERIFIER_UPSTREAM_URL` وتفعيله عبر `FAHEEM_PHONE_VERIFIER_APPROVAL`, `FAHEEM_PHONE_VERIFIER_URL`, `FAHEEM_PHONE_VERIFIER_TOKEN`).
   - التحقق من استلام إثبات الهاتف لرقم `09xxxxxxxx` واحد وإغلاق إعادة الاستخدام.
3. **حسابات Google Drive الحقيقية والجذور والـ ACL (`U07` / `U08`):**
   - تزويد ملفات الاعتماد (`Service Accounts` منفصلة للقراءة من مجلدات الكلية وللكتابة في جذور النسخ المُدارة)، وتعبئة معرفات المجلدات الحقيقية.
   - فحص الجذور قبل الحفظ ثم تطبيقها وفحصها:
     ```bash
     python manage.py mvp register-roots roots.json --dry-run
     python manage.py mvp register-roots roots.json
     python manage.py mvp drive-preflight
     ```
   - إجراء تجربة حية صغيرة على مجلدات الاختبار الحقيقية (`U08`: إعادة تسمية، حذف، نقل، استنفاد حصة `429`)، وتحديد آلية مزامنة التعليمي (`FAHEEM_TEACHING_SYNC_MODE`).
4. **خدمة الذكاء الاصطناعي الحية (`U18`):**
   - ضبط مزود ونموذج التوليد العربي ومفتاحه وميزانيته في حاوية `services/guides/` ومراجعة عينة مخرجات عربية للتأكد من الالتزام بالاستشهادات ورفض الحشو.

---

### المرحلة الثالثة — توريد بيانات وقرارات الكلية المعتمدة (`U03`, `U05`, `U06`, `U09`–`U13`, `U16`)
1. **استيراد الفهرس والمقررات والقوائم الحقيقية (`U03` / `U10`):**
   - تشغيل أوامر الاستيراد مع `--dry-run` أولاً ثم التنفيذ الفعلي:
     ```bash
     python manage.py mvp reference-import catalogue.json --dry-run
     python manage.py mvp roster-import roster.json --dry-run
     python manage.py mvp enrollment-import enrollments.json --dry-run
     ```
   - تحديد بادئات مصادر أدلة الهوية المعتمدة في `FAHEEM_IDENTITY_EVIDENCE_SOURCES` (`U10`).
2. **تسجيل قوالب كشوف العلامات PDF الرسمية (`U09`):**
   - تجهيز JSON كل قالب مُعتمد من الكلية والتحقق منه قبل التسجيل:
     ```bash
     python manage.py mvp register-profile profile.json --dry-run
     python manage.py mvp register-profile profile.json
     ```
3. **إدخال القواعد والقرارات الأكاديمية الموقعة والحالات الاختبارية (`U11` / `U12`):**
   - تثبيت المكونات ذات الأثر الرسمي في `FAHEEM_OFFICIAL_EFFECT_COMPONENTS` (`U11`).
   - تدقيق وإيداع نص القواعد والمرسوم (مثل 167/2026) والتحقق على حالات الكلية العملية الموقعة:
     ```bash
     python manage.py mvp stage-policy policy.json --dry-run
     python manage.py mvp verify-worked-cases worked-cases.json
     ```
4. **تثبيت سياسات الإظهار والترتيب والتقارير والمحتوى (`U05` / `U06` / `U13` / `U14` / `U16` / `U17`):**
   - ضبط المتغيرات في `.env`:
     - `U05`: `FAHEEM_CLAIM_CANDIDATE_APPROVAL` (`exact_id_only` أو `name_or_id`), `FAHEEM_VISITOR_DIRECTORY_APPROVAL`, `FAHEEM_MARKS_SOURCE_DISCLOSURE`
     - `U06`: مهلة `FAHEEM_CHALLENGE_TTL_MINUTES` وسياسة `lost_chat`
     - `U13`: `FAHEEM_RANKING_BOARDS`, `FAHEEM_RANKING_TOP_LIMIT`, `FAHEEM_RANKING_DEPARTMENT_YEARS`, `FAHEEM_RANKING_DISCLOSURE`
     - `U14`: `FAHEEM_REPORT_INSTITUTION_LABEL`, `FAHEEM_REPORT_NOTICE_LABEL`, `FAHEEM_REPORT_TRANSCRIPT_LABEL`, `FAHEEM_REPORT_FOOTNOTE_LABEL`
     - `U16`: `FAHEEM_SOFTWARE_HOSTS` (القائمة البيضاء لمصادر البرامج والزنقة)

---

### المرحلة الرابعة — اختبار الحمل والاستعادة والـ Pilot الرسمي وتوقيع الإطلاق (`U19`, `U20`, `U21`, `U22`)
1. **اختبار الحمل 500–2000 مستخدم متزامن على VPS (`U20`):**
   ```bash
   python deploy/acceptance/seed_load.py
   k6 run deploy/load.js
   ```
   *(مع مراقبة زمن الاستجابة `p95/p99` وسلوك التحديث المتزامن عبر `deploy/acceptance/load_corrections.py`.)*
2. **تجربة النسخ الاحتياطي والاستعادة الخارجية المستقلة (`U19`):**
   - أخذ لقطة عبر `python manage.py mvp checkpoint` واستعادتها في قاعدة معزولة مع التحقق من إيقاف الانبعاث وتكافؤ البيانات دون إعادة إحياء سجلات محذوفة.
3. **الاختبار التجريبي الرسمي Pilot (`U21`):**
   - اختيار مقرر واحد ودورة محددة وجمهور تجريبي محدود وتنفيذ:
     ```bash
     python manage.py mvp pilot-verify EXPECTED.json
     ```
4. **توقيع الإطلاق الكامل (`U01`, `U02`, `U22`):**
   - اعتماد وثيقة `Go/No-Go` وتأكيد توقيعات التصميم الفيزيائي والخطة المرجعية والفتح التدريجي للمنصة.
