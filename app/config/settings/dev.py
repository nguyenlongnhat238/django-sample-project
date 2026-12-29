"""Local development. Works without any configuration."""

from config.env import env_bool, env_list

from .base import *  # noqa: F403
from .base import SECRET_KEY as CONFIGURED_KEY

APP_ENV = "development"
DEBUG = env_bool("DEBUG", True)
SECRET_KEY = CONFIGURED_KEY or "dev-only-secret-key-do-not-use-in-production"
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
