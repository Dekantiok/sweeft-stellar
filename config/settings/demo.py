"""Demo settings — zero-dependency local run (SQLite file, no PostgreSQL).

Used by scripts/demo.sh so judges can clone and run with one command:

    ./scripts/demo.sh   # -> http://127.0.0.1:8000

Production keeps config.settings.production (PostgreSQL via env).
"""

import os

from .base import *  # noqa: F401,F403

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "demo-insecure-key-change-me")
DEBUG = True
ALLOWED_HOSTS = [h for h in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",") if h]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",  # noqa: F405 (gitignored)
    }
}

CSRF_TRUSTED_ORIGINS = ["http://localhost:8000", "http://127.0.0.1:8000"]
