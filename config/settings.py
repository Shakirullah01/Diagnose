import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

def _load_env_file(path: Path) -> None:
    """Load KEY=VALUE pairs from .env without requiring python-dotenv."""
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(path)
        return
    except ImportError:
        pass
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file(BASE_DIR / ".env")


SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")

DEBUG = os.getenv("DEBUG", "True").strip().lower() in ("1", "true", "yes", "on")

_allowed = os.getenv("ALLOWED_HOSTS", "").strip()
if _allowed:
    ALLOWED_HOSTS: list[str] = [h.strip() for h in _allowed.split(",") if h.strip()]
else:
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"] if DEBUG else []


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    # Must be before staticfiles so runserver does not duplicate static handling.
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    # local apps
    "accounts.apps.AccountsConfig",
    "surveys.apps.SurveysConfig",
    "children.apps.ChildrenConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "builtins": [
                "surveys.templatetags.survey_extras",
            ],
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.context_processors.feedback_form",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


DATABASE_URL = (os.getenv("DATABASE_URL") or "").strip()

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=int(os.getenv("DB_CONN_MAX_AGE", "600")),
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "Diagnose_db.db",
        }
    }


AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "ru-ru"
TIME_ZONE = "Europe/Moscow"
USE_I18N = True
USE_TZ = True

# Отображение и ввод дат в формате дд.мм.гггг (формы + шаблоны).
DATE_FORMAT = "d.m.Y"
SHORT_DATE_FORMAT = "d.m.Y"
DATE_INPUT_FORMATS = [
    "%d.%m.%Y",
    "%d.%m.%y",
    "%Y-%m-%d",
]

# Google Form for parent/guest feedback (change URL here to update all feedback links).
FEEDBACK_FORM_URL = os.getenv(
    "FEEDBACK_FORM_URL",
    "https://docs.google.com/forms/d/e/1FAIpQLSfuPAMFqXghrjKEZfVeyunNi3zO4rCJQA_N2D1ZRM5MnGUoYQ/viewform?usp=publish-editor",
)

# Temporary switch for Yandex Metrica iframe-based testing.
# True: do not add frame-ancestors CSP on exempt public pages.
METRIKA_IFRAME_TEST_MODE = os.getenv("METRIKA_IFRAME_TEST_MODE", "True").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Same storage in dev and prod so `collectstatic` on Render matches local behaviour.
STORAGES = {
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

# In DEBUG, serve missing files from static finders (no collectstatic required for every edit).
WHITENOISE_USE_FINDERS = DEBUG

# Long cache for versioned / hashed filenames when not in DEBUG (optional; safe default).
WHITENOISE_MAX_AGE = 60 if DEBUG else 31536000

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.User"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "parent_dashboard"
LOGOUT_REDIRECT_URL = "home"

# Email settings (development: send emails to console)
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = "noreply@example.com"

# GigaChat (parent result summaries). Freemium key for local prototype only.
GIGACHAT_ENABLED = os.getenv("GIGACHAT_ENABLED", "false").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
GIGACHAT_CREDENTIALS = (os.getenv("GIGACHAT_CREDENTIALS") or "").strip()
GIGACHAT_SCOPE = (os.getenv("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS").strip()
GIGACHAT_MODEL = (os.getenv("GIGACHAT_MODEL") or "GigaChat-2").strip()
GIGACHAT_OAUTH_URL = (
    os.getenv("GIGACHAT_OAUTH_URL") or "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
).strip()
GIGACHAT_API_BASE = (os.getenv("GIGACHAT_API_BASE") or "https://api.giga.chat/v1").strip()
# Windows often needs Минцифры CA; set false locally if SSL handshake fails.
GIGACHAT_VERIFY_SSL = os.getenv("GIGACHAT_VERIFY_SSL", "true").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

