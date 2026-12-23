import os

os.environ.setdefault(
    "DJANGO_SECRET_KEY", "insecure-local-development-key-do-not-use-in-production"
)
os.environ.setdefault("DJANGO_DEBUG", "true")
os.environ.setdefault("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0,api")

from config.settings.base import *  # noqa: F403
