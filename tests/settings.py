"""Settings for the test suite and for trying the package locally.

    python manage.py migrate
    python manage.py createsuperuser
    python manage.py runserver

Real Mux credentials, if you want them, come from the environment or from a
.env file beside manage.py (which git ignores). The tests never need them,
and never read the file.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _read_env_file(path):
    """KEY=VALUE lines into os.environ, without overriding what is set."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix("export ")
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


if "pytest" not in sys.modules:
    _read_env_file(BASE_DIR.parent / ".env")

SECRET_KEY = "not-a-secret-used-only-for-tests"
DEBUG = True
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "tests.testapp",
    "wagtail_mux",
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail.embeds",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "modelcluster",
    "taggit",
    "django_filters",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

# Wagtail's API v3, with the videos routes. Set WAGTAIL_MUX_TEST_API=off to
# check that the package works without it.
TEST_API = os.environ.get("WAGTAIL_MUX_TEST_API", "on") != "off"
if TEST_API:
    INSTALLED_APPS.append("wagtail.api.v3")

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
]

ROOT_URLCONF = "tests.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "test-project.sqlite3",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
STATIC_URL = "/static/"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

WAGTAIL_SITE_NAME = "wagtail-mux test project"
WAGTAILADMIN_BASE_URL = "http://localhost:8000"
WAGTAILSEARCH_BACKENDS = {
    "default": {"BACKEND": "wagtail.search.backends.database"}
}

# The test project swaps in its own video model, as a site might. Set
# WAGTAIL_MUX_TEST_MODEL=wagtail_mux.MuxVideo to run against the built-in one.
WAGTAIL_MUX_VIDEO_MODEL = os.environ.get("WAGTAIL_MUX_TEST_MODEL", "testapp.CustomVideo")

MUX_TOKEN_ID = os.environ.get("MUX_TOKEN_ID")
MUX_TOKEN_SECRET = os.environ.get("MUX_TOKEN_SECRET")
MUX_WEBHOOK_SECRET = os.environ.get("MUX_WEBHOOK_SECRET")
MUX_SIGNING_KEY_ID = os.environ.get("MUX_SIGNING_KEY_ID")
MUX_SIGNING_PRIVATE_KEY = os.environ.get("MUX_SIGNING_PRIVATE_KEY")
# Set MUX_IMPORT_UNKNOWN_ASSETS=false when the Mux environment holds assets
# that have nothing to do with this project.
MUX_IMPORT_UNKNOWN_ASSETS = os.environ.get("MUX_IMPORT_UNKNOWN_ASSETS", "true") != "false"
