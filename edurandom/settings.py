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


# Vercel sets VERCEL=1 on its build machines and servers. There we default to
# production mode, so forgetting DJANGO_DEBUG can't leave debug pages public.
ON_VERCEL = bool(os.environ.get("VERCEL"))

DEBUG = env_bool("DJANGO_DEBUG", not ON_VERCEL)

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
# On Vercel, accept the deployment's own addresses (the production domain, the
# per-branch preview URL and the per-deployment URL) without extra settings.
# A custom domain still goes in DJANGO_ALLOWED_HOSTS.
for _var in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL"):
    _host = os.environ.get(_var, "").strip()
    if _host and _host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_host)
        CSRF_TRUSTED_ORIGINS.append(f"https://{_host}")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.github",
    "allauth.socialaccount.providers.google",
    "allauth.socialaccount.providers.microsoft",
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
    "allauth.account.middleware.AccountMiddleware",
    "tool.middleware.VercelRequestContextMiddleware",
    # The student-facing pages are shown inside Moodle in an iframe, so they are
    # marked with @xframe_options_exempt. Everything else (the admin) is not.
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "edurandom.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Project-wide template overrides (e.g. allauth pages) live in templates/.
        "DIRS": [BASE_DIR / "templates"],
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

# --- Educator accounts (django-allauth) -------------------------------------
# Educators sign up with an email address, or with GitHub, Google or Microsoft
# once that provider's OAuth app keys are set in the environment. A provider
# without keys simply doesn't appear on the login page.
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
LOGIN_REDIRECT_URL = "dashboard"
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_LOGOUT_ON_GET = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True  # sign in with GitHub to an account with the same verified email
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True


def _oauth_app(prefix):
    client_id = os.environ.get(f"{prefix}_CLIENT_ID", "")
    secret = os.environ.get(f"{prefix}_CLIENT_SECRET", "")
    return [{"client_id": client_id, "secret": secret}] if client_id and secret else []


SOCIALACCOUNT_PROVIDERS = {
    "github": {"APPS": _oauth_app("GITHUB"), "SCOPE": ["user:email"]},
    "google": {"APPS": _oauth_app("GOOGLE"), "SCOPE": ["profile", "email"]},
    "microsoft": {"APPS": _oauth_app("MICROSOFT"), "TENANT": "organizations"},
}

# --- Email (verification links, password resets) ---------------------------
# With RESEND_API_KEY set, email goes out through Resend's HTTP API (via
# django-anymail). DJANGO_DEFAULT_FROM_EMAIL must then be an address on a
# domain verified in Resend, e.g. "edurandom <noreply@mail.example.org>".
# DJANGO_EMAIL_BACKEND picks any other Django backend (e.g. SMTP with the
# usual EMAIL_HOST settings). With neither, emails are printed to the terminal,
# which is what local development uses; on a server nobody would see them.
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
DEFAULT_FROM_EMAIL = os.environ.get("DJANGO_DEFAULT_FROM_EMAIL", "edurandom <noreply@example.com>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
if os.environ.get("DJANGO_EMAIL_BACKEND"):
    EMAIL_BACKEND = os.environ["DJANGO_EMAIL_BACKEND"]
    EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", EMAIL_PORT == 587)
    EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", EMAIL_PORT == 465)
elif RESEND_API_KEY:
    EMAIL_BACKEND = "anymail.backends.resend.EmailBackend"
    ANYMAIL = {"RESEND_API_KEY": RESEND_API_KEY}
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
CAN_SEND_EMAIL = EMAIL_BACKEND != "django.core.mail.backends.console.EmailBackend" or DEBUG

# Verification is "optional" whenever email can actually be delivered: new
# accounts get a link straight away, but nobody is locked out, and anyone who
# signed up before email worked can verify from the dashboard. Moodle's content
# picker only matches a teacher to a *verified* address (tool/lti.py), so that
# is what verifying unlocks. On a server that can't send email it is "none",
# since a link nobody receives would only get in the way.
# EDURANDOM_EMAIL_VERIFICATION ("none", "optional", "mandatory") overrides it.
ACCOUNT_EMAIL_VERIFICATION = os.environ.get(
    "EDURANDOM_EMAIL_VERIFICATION", "optional" if CAN_SEND_EMAIL else "none"
)
ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION = True
ACCOUNT_EMAIL_SUBJECT_PREFIX = "edurandom: "

LANGUAGE_CODE = "en-au"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Generated files and uploaded scripts. With the EDURANDOM_S3_* variables set
# they go to a private S3-compatible bucket (Cloudflare R2 in production; any
# other S3-compatible store works by changing the variables). Without them
# they go to a local folder, which is what local development uses. Vercel's
# disk is read-only apart from /tmp, and /tmp is wiped whenever a server
# instance is recycled, so on Vercel files only last if the bucket is set up.
_default_media = Path("/tmp/edurandom-media") if ON_VERCEL else BASE_DIR / "media"
MEDIA_ROOT = Path(os.environ.get("EDURANDOM_MEDIA_ROOT", _default_media))
MEDIA_URL = "media/"

S3_BUCKET = os.environ.get("EDURANDOM_S3_BUCKET", "").strip()
USE_S3 = bool(S3_BUCKET)

# Preview deployments write new files under preview/ so they can't replace
# anything production made, and are easy to find and clear out later.
UPLOAD_PREFIX = "preview/" if os.environ.get("VERCEL_ENV") == "preview" else ""

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

if USE_S3:
    from urllib.parse import urlsplit

    from botocore.config import Config as _BotoConfig

    def _endpoint(url):
        # R2's dashboard shows the "S3 API" URL with the bucket name on the end
        # (https://<account>.r2.cloudflarestorage.com/<bucket>); keep only the host.
        parts = urlsplit(url.strip())
        return f"{parts.scheme or 'https'}://{parts.netloc or parts.path.split('/')[0]}"

    for _required in ("EDURANDOM_S3_ENDPOINT_URL", "EDURANDOM_S3_ACCESS_KEY_ID", "EDURANDOM_S3_SECRET_ACCESS_KEY"):
        if not os.environ.get(_required, "").strip():
            raise RuntimeError(f"EDURANDOM_S3_BUCKET is set, so {_required} must be set too.")

    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": S3_BUCKET,
            "endpoint_url": _endpoint(os.environ["EDURANDOM_S3_ENDPOINT_URL"]),
            "access_key": os.environ["EDURANDOM_S3_ACCESS_KEY_ID"].strip(),
            "secret_key": os.environ["EDURANDOM_S3_SECRET_ACCESS_KEY"].strip(),
            # R2 takes "auto"; AWS and others want their real region.
            "region_name": os.environ.get("EDURANDOM_S3_REGION", "auto").strip() or "auto",
            "default_acl": None,  # The bucket stays private.
            "querystring_auth": True,  # Links are presigned and expire.
            "querystring_expire": 300,
            "file_overwrite": False,  # Never replace an existing object.
            "client_config": _BotoConfig(
                signature_version="s3v4",
                # Only send checksums the API asks for; not every
                # S3-compatible store accepts boto3's newer default ones.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        },
    }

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
# "vercel" runs each script in its own Vercel Sandbox microVM (no network, no
# secrets); see tool/sandbox.py. It's the default when running on Vercel.
# "local" runs Rscript as a subprocess of the web app. It is only for local
# development: educator scripts are NOT sandboxed.
EDURANDOM_RUNNER = os.environ.get("EDURANDOM_RUNNER", "vercel" if os.environ.get("VERCEL") else "local")
EDURANDOM_SANDBOX_REGION = os.environ.get("EDURANDOM_SANDBOX_REGION", "syd1")
# Hobby allows 5,000 sandbox runs a month across everyone. This stops one
# teacher's activities from using them all. 0 turns the cap off.
# Teachers can list extra packages for their scripts. These limit each install.
EDURANDOM_MAX_PACKAGES_PER_SCRIPT = int(os.environ.get("EDURANDOM_MAX_PACKAGES_PER_SCRIPT", "15"))
EDURANDOM_PACKAGE_BUILD_SECONDS = int(os.environ.get("EDURANDOM_PACKAGE_BUILD_SECONDS", "90"))
EDURANDOM_PACKAGE_INSTALLS_PER_TEACHER_PER_DAY = int(os.environ.get("EDURANDOM_PACKAGE_INSTALLS_PER_TEACHER_PER_DAY", "10"))
EDURANDOM_RUNS_PER_TEACHER_PER_DAY = int(os.environ.get("EDURANDOM_RUNS_PER_TEACHER_PER_DAY", "300"))
EDURANDOM_RSCRIPT = os.environ.get("EDURANDOM_RSCRIPT", "Rscript")
EDURANDOM_PYTHON = os.environ.get("EDURANDOM_PYTHON", "python3")
EDURANDOM_RUN_TIMEOUT_SECONDS = int(os.environ.get("EDURANDOM_RUN_TIMEOUT_SECONDS", "60"))
EDURANDOM_MAX_OUTPUT_FILES = int(os.environ.get("EDURANDOM_MAX_OUTPUT_FILES", "20"))
EDURANDOM_MAX_OUTPUT_BYTES = int(os.environ.get("EDURANDOM_MAX_OUTPUT_BYTES", str(50 * 1024 * 1024)))

# File sets: a zip of ready-made files, one folder per variant. Vercel refuses
# request bodies over 4.5 MB, so uploads there are capped at 4 MB of zip
# (CSV compresses well, so that's usually 15 MB or more of data). Each
# variant has the same limits as one script run's output.
EDURANDOM_MAX_FILESET_ZIP_BYTES = int(
    os.environ.get("EDURANDOM_MAX_FILESET_ZIP_BYTES", str((4 if os.environ.get("VERCEL") else 100) * 1024 * 1024))
)
EDURANDOM_MAX_FILESET_BYTES = int(os.environ.get("EDURANDOM_MAX_FILESET_BYTES", str(200 * 1024 * 1024)))
EDURANDOM_MAX_FILESET_FILES = int(os.environ.get("EDURANDOM_MAX_FILESET_FILES", "2000"))
EDURANDOM_MAX_FILESET_VARIANTS = int(os.environ.get("EDURANDOM_MAX_FILESET_VARIANTS", "500"))

# How long the signed links on a student's page stay valid.
EDURANDOM_LINK_MAX_AGE_SECONDS = int(os.environ.get("EDURANDOM_LINK_MAX_AGE_SECONDS", str(8 * 3600)))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
