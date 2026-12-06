"""Test settings. The database stays PostgreSQL so tests match production behaviour."""

import os

os.environ.setdefault("SECRET_KEY", "test-only-secret-key")

from config.settings import *

STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
SECURE_SSL_REDIRECT = False
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
EMAIL_ENABLED = True
TRUST_REVERSE_PROXY = False
