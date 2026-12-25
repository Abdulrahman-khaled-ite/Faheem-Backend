# دليل تشغيل وإدارة المالكين والأدمنين (`@abd404404` و`@KhalidSinan`)

يربط هذا الدليل بين مواصفات الأمان (`DSD-08`, `DSD-12`, `sprints/08-telegram-administration.md`, `U15`) وبين الأوامر الفعلية في `FaheemBE/project/apps/mvp/admin_access.py` و`telegram.py` و`management/commands/mvp.py`.

## 1. المالكون الأساسيون المعتمدون في [owners.json](./owners.json)

| الحساب | الاسم / الوصف | المعرّف الرقمي (`telegram_id`) | الرتبة والصلاحيات |
|---|---|---|---|
| `@abd404404` | عبدالرحمن | `6370313507` | `super_admin` (مالك أساسي بصلاحيات كاملة) |
| `@KhalidSinan` | خالد سنان | `752900071` | `super_admin` (مالك أساسي بصلاحيات كاملة) |

---

## 2. تفعيل المالكين الاثنين معاً على السيرفر (أمر واحد من الجاهز)

1. فعّل مؤقتاً في `.env` على السيرفر:
   ```env
   FAHEEM_ADMIN_BOOTSTRAP=True
   ```
2. افحص أولاً بدون كتابة ثم طبّق التهيئة من داخل `FaheemBE/project`:
   ```bash
   python manage.py mvp bootstrap-owners ../../deploy/admins/owners.json --dry-run
   python manage.py mvp bootstrap-owners ../../deploy/admins/owners.json
   ```
3. أعد إغلاق التهيئة فوراً في `.env`:
   ```env
   FAHEEM_ADMIN_BOOTSTRAP=False
   ```
4. للتحقق من حفظ المالكين الاثنين:
   ```bash
   python manage.py mvp admin-status
   ```

---

## 3. النطاقات الستة المعتمدة للأدمنين الإضافيين (`admin_access.SCOPES`)

| النطاق | الصلاحيات الممنوحة |
|---|---|
| `operations` | حالة المنصة، الفحوصات، إعادة المسح (`/rescan`, `/pause`, `/resume`, `/stats`, `/health`, `/metrics`, `/operation`) |
| `publication` | إدارة مصادر الكلية ودورات النشر والإصلاح والتقارير الرسمية |
| `policy` | رفع مسودات القواعد الأكاديمية، التفعيل، التراجع، والاستثناءات (`/stage_policy`, `/activate_policy`, `/rollback_policy`) |
| `identity` | مراجعة طلبات ربط الهوية، الدمج، الفصل، وتجاوز فقدان المحادثة (`/claim_review`, `/relink_account`, `/recover_student_chat`) |
| `content` | مراجعة مساهمات الطلبة، النصائح، المصادر المعتمدة، والبلاغات (`/moderation`, `/curate`, `/material_reports`) |
| `alerts` | استلام تنبيهات التشغيل الحساسة على تيليغرام وإعادة الإرسال اليدوي الموثّق |

---

## 4. إدارة الأدمنين من داخل تيليغرام (متاحة لأي من المالكين `6370313507` أو `752900071`)

- **إضافة أدمن جديد أو منحه صلاحيات مخصصة:**
  ```text
  /admin <TELEGRAM_ID> content,publication
  ```
- **تعديل/تقليص صلاحيات أدمن (يُبطل أزرار callbacks السابقة تلقائياً):**
  ```text
  /admin <TELEGRAM_ID> content
  ```
- **إيقاف صلاحيات أدمن أو عزله (`active=false` و`scopes=[]` وحجب التنبيهات):**
  ```text
  /admin <TELEGRAM_ID> disable
  ```
- **مراجعة سجل التدقيق:**
  ```text
  /audit
  ```
- **تعيين مفوّضَي تعافي مستقلين (للطوارئ):**
  ```text
  /recovery_approver <APPROVER_1_ID> enable recovery:approver1:2026-12-25
  /recovery_approver <APPROVER_2_ID> enable recovery:approver2:2026-12-25
  ```
  *(ملاحظة حماية: لا يمكن لأي مشرف أو عبر `/admin disable` تعطيل مالك `super_admin`؛ استبدال `super_admin` يتم حصراً عبر مسار الاسترداد الثنائي بموافقتي مفوضَي التعافي.)*
