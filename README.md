# فهيم — Faheem

يخدم فهيم طلاب كلية الهندسة المعلوماتية في جامعة دمشق عبر بوابة عربية وواجهة REST وبوت تيليغرام. يدير Django حسابات الطلاب، ونشر العلامات الرسمية، والتقييم الأكاديمي، والمكتبة، وطوابير المعالجة. تعمل خدمتا استخراج العلامات وإعداد أدلة المراجعة على شبكة خاصة.

## تشغيل بيئة التطوير

استخدم Python 3.13 وقاعدة PostgreSQL. أنشئ بيئة افتراضية من جذر المستودع.

```bash
python -m venv .venv
```

فعّلها باستخدام `.venv\Scripts\Activate.ps1` على Windows أو `source .venv/bin/activate` على Linux وmacOS، ثم ثبّت الاعتماديات.

```bash
python -m pip install -r FaheemBE/project/requirements.txt
cd FaheemBE/project
```

انسخ `.env.example` إلى `.env` واضبط `DATABASE_URL` لقاعدة التطوير. تعمل الصفحة العامة على SQLite للتطوير المعزول. تتطلب عمليات فهيم، واجهة API واختبارات النشر PostgreSQL.

```bash
python manage.py migrate
python manage.py test
python manage.py runserver
```

تتوفر البوابة على `http://127.0.0.1:8000/` وحالة الجاهزية على `/api/v1/health/ready`. اعرض أوامر استيراد مراجع الكلية، والمعالجة، وتيليغرام باستخدام `python manage.py mvp --help`.

## النشر والقبول

تضم [تعليمات النشر](deploy/README.md) إعداد Docker Compose، ومسار نقل قاعدة البيانات الموجودة، وتشغيل العمال، والاستعادة. يربط [سجل قبول الـMVP](deploy/acceptance/README.md) المتطلبات باختبارات التنفيذ ويوضح ما يحتاج إلى اعتماد الكلية أو التحقق في بيئة النشر.

Django هو إطار العمل المعتمد لتنفيذ الـMVP. تطبّق وحدته [`apps/mvp`](FaheemBE/project/apps/mvp) قواعد العمل المذكورة في وثائق التصميم.
