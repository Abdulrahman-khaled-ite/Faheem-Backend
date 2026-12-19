"""
Django settings for Faheem project.
Enterprise-grade modular architecture.
"""

from pathlib import Path
import sys
import environ
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Add BASE_DIR to Python path for app discovery
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# Initialize environment variables
env = environ.Env(
    DEBUG=(bool, True),
    SECRET_KEY=(str, ''),
    ALLOWED_HOSTS=(list, ['localhost', '127.0.0.1']),
    DATABASE_URL=(str, f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
    CORS_ALLOWED_ORIGINS=(list, ['http://localhost:3000', 'http://127.0.0.1:3000']),
    TELEGRAM_BOT_TOKEN=(str, ''),
    TELEGRAM_WEBHOOK_SECRET=(str, ''),
    TELEGRAM_ADMIN_CHAT_ID=(str, ''),
    GOOGLE_ACCOUNT_EMAIL=(str, ''),
    GOOGLE_DRIVE_ROOT_FOLDER_ID=(str, '1S2Gyrk8cWTQoOALM1YBYL6fTUEigAmTe'),
    GOOGLE_SERVICE_ACCOUNT_FILE=(str, 'credentials.json'),
)

# Read .env file if it exists
env_file = BASE_DIR / '.env'
if env_file.exists():
    environ.Env.read_env(str(env_file))

DEBUG = env('DEBUG')
SECRET_KEY = env('SECRET_KEY') or ('django-insecure-faheem-local-development' if DEBUG else '')
if not DEBUG and (not SECRET_KEY or SECRET_KEY.startswith('django-insecure-')
                  or SECRET_KEY == 'change-me-to-a-secure-random-secret-key'):
    raise ImproperlyConfigured('Set a deployment-specific SECRET_KEY outside development.')
LEGACY_FAHEEM_ENABLED = env.bool('LEGACY_FAHEEM_ENABLED', default=False)
ALLOWED_HOSTS = env('ALLOWED_HOSTS')

# Application definition
DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_PARTY_APPS = [
    'rest_framework',
    'corsheaders',
]

LOCAL_APPS = [
    'apps.academic.apps.AcademicConfig',
    'apps.drive_sync.apps.DriveSyncConfig',
    'apps.ingestion.apps.IngestionConfig',
    'apps.telegram_bot.apps.TelegramBotConfig',
    'apps.operations.apps.OperationsConfig',
    'apps.api.apps.ApiConfig',
    'apps.mvp',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'apps.mvp.middleware.RequestTelemetryMiddleware',
    'apps.mvp.middleware.RecoveryHoldMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'project.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'project.wsgi.application'

# Database configuration
DATABASES = {
    'default': env.db('DATABASE_URL', default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")
}
if env('DB_HOST', default=''):
    DATABASES['default'] = {
        'ENGINE': 'django.db.backends.postgresql',
        'HOST': env('DB_HOST'),
        'PORT': env('DB_PORT', default='5432'),
        'NAME': env('DB_DATABASE'),
        'USER': env('DB_USERNAME'),
        'PASSWORD': env('DB_PASSWORD'),
        'CONN_MAX_AGE': 30,
    }
if not DEBUG and DATABASES['default']['ENGINE'] != 'django.db.backends.postgresql':
    raise ImproperlyConfigured('PostgreSQL is required outside development.')

SESSION_COOKIE_SECURE = env.bool('SESSION_SECURE_COOKIE', default=not DEBUG)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=[])
MVP_TRUST_PROXY = env.bool('FAHEEM_TRUST_PROXY', default=False)
if MVP_TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
if not DEBUG and not SESSION_COOKIE_SECURE:
    raise ImproperlyConfigured('Secure cookies are required outside development.')

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'ar'
TIME_ZONE = 'Asia/Damascus'
USE_I18N = True
USE_TZ = True

# Static & Media Files
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

MVP_PRIVATE_ROOT = Path(env('FAHEEM_PRIVATE_ROOT', default=str(BASE_DIR / 'media/private-mvp')))
MVP_REDIS_URL = env('FAHEEM_REDIS_URL', default='redis://127.0.0.1:6379/0')
MVP_REDIS_PREFIX = env('FAHEEM_REDIS_PREFIX', default='faheem:mvp')
MVP_PUBLIC_URL = env('APP_URL', default='http://localhost:8000')
MVP_PREVIOUS_APP_KEY = env('FAHEEM_PREVIOUS_APP_KEY', default='')
MVP_CONFIG = {
    key: env.bool(f'FAHEEM_{key.upper()}', default=False)
    for key in (
        'academic_reads', 'academic_claims', 'content_reads', 'content_publication',
        'guide_generation', 'official_ingestion', 'policy_activation', 'managed_deletion',
        'admin_bootstrap', 'recovery_hold', 'request_telemetry', 'redis_read_rate_limits',
    )
}
MVP_CONFIG.update({
    key: env(f'FAHEEM_{key.upper()}', default='')
    for key in (
        'contribution_policy', 'scanner_url', 'scanner_token', 'guide_token', 'ranking_approval',
        'ranking_ties', 'faculty_drive_credentials', 'managed_drive_credentials', 'managed_drive_folder',
        'ingestion_token', 'phone_verifier_url', 'phone_verifier_token', 'phone_verifier_approval',
        'pdf_renderer', 'checkpoint_key', 'claim_candidate_approval', 'record_directory_approval',
        'visitor_directory_approval', 'lost_chat_recovery_approval', 'guide_model_version',
        'guide_model_approval', 'marks_source_disclosure', 'telegram_polling_token',
    )
})

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'faheem_requests': {'class': 'logging.StreamHandler'}},
    'loggers': {'faheem.requests': {'handlers': ['faheem_requests'], 'level': 'INFO', 'propagate': False}},
}
MVP_CONFIG.update({
    'telegram_token': env('FAHEEM_TELEGRAM_TOKEN', default=env('TELEGRAM_BOT_TOKEN')),
    'telegram_secret': env('FAHEEM_TELEGRAM_SECRET', default=env('TELEGRAM_WEBHOOK_SECRET')),
    'guide_url': env('FAHEEM_GUIDE_URL', default='http://guides:8080'),
    'ingestion_url': env('FAHEEM_INGESTION_URL', default='http://ingestion:8080'),
    'software_hosts': env.list('FAHEEM_SOFTWARE_HOSTS', default=[]),
    'managed_drive_acl': env.list('FAHEEM_MANAGED_DRIVE_ACL', default=[]),
    'identity_evidence_sources': env.list('FAHEEM_IDENTITY_EVIDENCE_SOURCES', default=[]),
    'official_effect_components': env.list('FAHEEM_OFFICIAL_EFFECT_COMPONENTS', default=[]),
    'ranking_boards': env.list('FAHEEM_RANKING_BOARDS', default=['overall', 'study_year', 'department', 'course']),
    'ranking_top_limit': max(1, min(200, env.int('FAHEEM_RANKING_TOP_LIMIT', default=50))),
    'ranking_department_years': [
        int(y) for y in env.list('FAHEEM_RANKING_DEPARTMENT_YEARS', default=['4', '5'])
        if str(y).strip().isdigit() and 1 <= int(str(y).strip()) <= 5
    ],
    'ranking_disclosure': env('FAHEEM_RANKING_DISCLOSURE', default='pseudonymous').strip().lower(),
    'report_institution_label': env('FAHEEM_REPORT_INSTITUTION_LABEL', default='فهيم · كلية الهندسة المعلوماتية').strip(),
    'report_notice_label': env('FAHEEM_REPORT_NOTICE_LABEL', default='إشعار نتيجة').strip(),
    'report_transcript_label': env('FAHEEM_REPORT_TRANSCRIPT_LABEL', default='كشف العلامات').strip(),
    'report_footnote_label': env(
        'FAHEEM_REPORT_FOOTNOTE_LABEL',
        default='وثيقة إلكترونية صادرة عن منصة فهيم استناداً إلى المنشورات الرسمية المعتمدة.',
    ).strip(),
    'managed_marks_year_folders': env.json('FAHEEM_MANAGED_MARKS_YEAR_FOLDERS', default={}),
    'open_academic_year': env.int('FAHEEM_OPEN_ACADEMIC_YEAR', default=0),
    'poll_interval_minutes': env.int('FAHEEM_POLL_INTERVAL_MINUTES', default=5),
    'teaching_sync_mode': env('FAHEEM_TEACHING_SYNC_MODE', default='polling').strip().lower(),
    'ops_outbox_lag_seconds': max(0, env.int('FAHEEM_OPS_OUTBOX_LAG_SECONDS', default=900)),
    'ops_projection_lag_seconds': max(0, env.int('FAHEEM_OPS_PROJECTION_LAG_SECONDS', default=900)),
    'telemetry_sample_every': max(1, env.int('FAHEEM_TELEMETRY_SAMPLE_EVERY', default=10)),
    'student_ip_limit': max(1, env.int('FAHEEM_STUDENT_IP_LIMIT', default=60)),
    'guide_daily_budget': env.int('FAHEEM_GUIDE_DAILY_BUDGET', default=50),
    'session_idle_minutes': max(1, min(1440, env.int('FAHEEM_SESSION_IDLE_MINUTES', default=30))),
    'session_hours': max(1, min(168, env.int('FAHEEM_SESSION_HOURS', default=12))),
    'challenge_ttl_minutes': max(1, min(60, env.int('FAHEEM_CHALLENGE_TTL_MINUTES', default=10))),
    'phone_proof_attempts': max(1, min(10, env.int('FAHEEM_PHONE_PROOF_ATTEMPTS', default=5))),
    'login_phone_limit': max(1, env.int('FAHEEM_LOGIN_PHONE_LIMIT', default=8)),
    'claim_candidate_limit': max(1, min(50, env.int('FAHEEM_CLAIM_CANDIDATE_LIMIT', default=15))),
    'reset_cooldown_seconds': max(1, min(600, env.int('FAHEEM_RESET_COOLDOWN_SECONDS', default=60))),
    'alert_window_minutes': env.int('FAHEEM_ALERT_WINDOW_MINUTES', default=10),
    'component_only_updates': env.bool('FAHEEM_COMPONENT_ONLY_UPDATES', default=True),
    'pdf_limit': 16 * 1024 * 1024,
})

# Django REST Framework Settings
REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAdminUser'],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',
    ],
    'DEFAULT_PARSER_CLASSES': [
        'rest_framework.parsers.JSONParser',
        'rest_framework.parsers.MultiPartParser',
        'rest_framework.parsers.FormParser',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 25,
    'DATETIME_FORMAT': '%Y-%m-%d %H:%M:%S',
}

# CORS Settings
CORS_ALLOWED_ORIGINS = env('CORS_ALLOWED_ORIGINS')
CORS_ALLOW_CREDENTIALS = True

# Custom Faheem Integration Settings
FAHEEM_CONFIG = {
    'GOOGLE_ACCOUNT_EMAIL': env('GOOGLE_ACCOUNT_EMAIL'),
    'GOOGLE_DRIVE_ROOT_FOLDER_ID': env('GOOGLE_DRIVE_ROOT_FOLDER_ID'),
    'GOOGLE_SERVICE_ACCOUNT_FILE': BASE_DIR / env('GOOGLE_SERVICE_ACCOUNT_FILE'),
    'TELEGRAM_BOT_TOKEN': env('TELEGRAM_BOT_TOKEN'),
    'TELEGRAM_WEBHOOK_SECRET': env('TELEGRAM_WEBHOOK_SECRET'),
    'TELEGRAM_ADMIN_CHAT_ID': env('TELEGRAM_ADMIN_CHAT_ID'),
    'INGESTION_TEMP_DIR': BASE_DIR / env('INGESTION_TEMP_DIR', default='media/ingestion'),
}
