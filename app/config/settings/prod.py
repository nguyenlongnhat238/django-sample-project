"""Production. Refuses to start when a required value is missing."""

from django.core.exceptions import ImproperlyConfigured

from config.env import env_bool, env_int, env_list, require

from .base import *  # noqa: F403

SECRET_KEY = require("SECRET_KEY")
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("SECRET_KEY must have at least 50 characters.")

for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST"):
    require(name)
require("REDIS_PASSWORD")

# Mail links carry a token: they must point to a real client, over TLS.
for name in ("ACTIVATION_URL", "PASSWORD_RESET_URL"):
    if not require(name).startswith("https://"):
        raise ImproperlyConfigured(f"{name} must be an https URL.")

require("ALLOWED_HOSTS")
# The container health checks call the app on the loopback address.
ALLOWED_HOSTS = [*env_list("ALLOWED_HOSTS"), "localhost", "127.0.0.1"]

# TLS ends at a reverse proxy, which tells the app about it with this header.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
SECURE_REDIRECT_EXEMPT = [r"^health/"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 31536000)
# Both affect the whole domain and are hard to undo, so the owner has to ask for them.
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", False)
# The two checks that ask for them.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
}
