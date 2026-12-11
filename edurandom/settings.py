"""
Django settings for edurandom.

Everything that differs between your laptop and a deployed server is read from
environment variables, so the same code runs in both places. See .env.example.
"""

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).lower() in ("1", "true", "yes", "on")


DEBUG = env_bool("DJANGO_DEBUG", True)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Set DJANGO_SECRET_KEY when DJANGO_DEBUG is off.")
    SECRET_KEY = "dev-only-insecure-secret-key"

# Used to turn an LMS user id into a stable pseudonymous "student key" that
# scripts see. Keep it fixed once students have files: changing it changes
# every student key (but not their seed).
STUDENT_KEY_SECRET = os.environ.get("EDURANDOM_STUDENT_KEY_SECRET", SECRET_KEY)

ALLOWED_HOSTS = [
    h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "*" if DEBUG else "").split(",") if h.strip()
]
CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "pylti1p3.contrib.django.lti1p3_tool_config",
    "tool",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # The student-facing pages are shown inside Moodle in an iframe, so they are
    # marked with @xframe_options_exempt. Everything else (the admin) is not.
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "edurandom.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "edurandom.wsgi.application"

# DATABASE_URL looks like postgres://user:pass@host:5432/dbname (Neon gives you
# one). Without it we fall back to a local SQLite file, which is fine for tests.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=0,
    )
}

# pylti1p3 keeps short-lived LTI launch state (nonces, the launch token) in the
# Django cache. A database cache works on serverless hosts too, where memory is
# not shared between requests. Create it with `manage.py createcachetable`.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "edurandom_cache",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-au"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Generated files and uploaded scripts. Locally this is a folder; in production
# it will be S3-compatible object storage (Cloudflare R2).
MEDIA_ROOT = Path(os.environ.get("EDURANDOM_MEDIA_ROOT", BASE_DIR / "media"))
MEDIA_URL = "media/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Behind Moodle the tool runs in an iframe on another site, so in production
# cookies must be SameSite=None and Secure. Locally Moodle (localhost:8080) and
# the tool (localhost:8000) count as the same site, so the defaults work.
if not DEBUG:
    SESSION_COOKIE_SAMESITE = "None"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SAMESITE = "None"
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Script runner -----------------------------------------------------------
# "local" runs Rscript as a subprocess of the web app. It is only for local
# development: educator scripts are NOT sandboxed. The production runner will
# start one locked-down container per job (Fly.io Machines).
EDURANDOM_RUNNER = os.environ.get("EDURANDOM_RUNNER", "local")
EDURANDOM_RSCRIPT = os.environ.get("EDURANDOM_RSCRIPT", "Rscript")
EDURANDOM_RUN_TIMEOUT_SECONDS = int(os.environ.get("EDURANDOM_RUN_TIMEOUT_SECONDS", "60"))
EDURANDOM_MAX_OUTPUT_FILES = int(os.environ.get("EDURANDOM_MAX_OUTPUT_FILES", "20"))
EDURANDOM_MAX_OUTPUT_BYTES = int(os.environ.get("EDURANDOM_MAX_OUTPUT_BYTES", str(50 * 1024 * 1024)))

# How long the signed links on a student's page stay valid.
EDURANDOM_LINK_MAX_AGE_SECONDS = int(os.environ.get("EDURANDOM_LINK_MAX_AGE_SECONDS", str(8 * 3600)))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
