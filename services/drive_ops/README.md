# `services/drive_ops` — أداة إدارة مجلدات وملفات Google Drive لمشروع فهيم

أداة تشغيل مستقلة ومضمونة التكرار (`Idempotent`) لبناء شجرة مجلدات الكلية ورفع الملفات منفردةً أو بالدفعات عبر Google Drive API v3، مع الحفاظ التام على أن تبقى هوية قراءة الكلية في فهيم (`FAHEEM_FACULTY_DRIVE_CREDENTIALS`) بصلاحية `drive.readonly` فقط ومعزولة عن مجلد فهيم المُدار (`FAHEEM_MANAGED_DRIVE_FOLDER`).

## 1. تعيين اعتمادات المشغّل

يدعم المشغّل كلاً من **Service Account JSON** (للـ Shared Drives) و**User OAuth Authorized User JSON** (لـ My Drive الشخصي):
```bash
export FAHEEM_DRIVE_OPERATOR_CREDENTIALS=/path/to/operator-credentials.json
```

## 2. الأوامر الأساسية (جرّب `--dry-run` أولاً دائماً)

1. **بناء شجرة المجلدات الكاملة (`ensure-folders`) + توليد قالب `register-roots`:**
   ```bash
   FaheemBE\Scripts\python.exe -m services.drive_ops ensure-folders \
     --root-id <FACULTY_ROOT_FOLDER_ID> \
     --plan full \
     --academic-years 2025 2026 \
     --emit-roots-file roots_template.json \
     --dry-run
   ```
   *(احذف `--dry-run` للتنفيذ الفعلي، ويمكن تحديد `--plan study` أو `--plan marks` أو `--years "سنة اولى"`.)*

2. **رفع ملف واحد (`upload-file`):**
   ```bash
   FaheemBE\Scripts\python.exe -m services.drive_ops upload-file \
     --file ./lecture1.pdf \
     --root-id <FACULTY_ROOT_FOLDER_ID> \
     --drive-path "سنة اولى/البرمجة 1/محاضرات" \
     --on-conflict skip \
     --create-folders \
     --dry-run
   ```

3. **رفع عدة ملفات دفعة واحدة (`upload-batch`) من مجلد محلي أو ملف فهرس JSON:**
   ```bash
   FaheemBE\Scripts\python.exe -m services.drive_ops upload-batch \
     --root-id <FACULTY_ROOT_FOLDER_ID> \
     --source-dir ./local_drive_tree \
     --on-conflict skip \
     --report-file ./upload_report.json \
     --dry-run
   ```

4. **التحقق من الجذور مع نواة فهيم (`FaheemBE/project`):**
   ```bash
   python manage.py mvp register-roots roots_template.json --dry-run
   python manage.py mvp drive-preflight
   ```
