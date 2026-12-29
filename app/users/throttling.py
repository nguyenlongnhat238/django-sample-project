"""Limits on the authentication endpoints. The counters live in Redis.

When Redis is down these limits answer 503 instead of letting requests through: an outage
must not become a window for unlimited password guessing, and no mail could be queued anyway.
"""

import logging
from collections.abc import Mapping

from django.core.cache import cache
from django.utils.crypto import salted_hmac
from redis import RedisError
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle

from core.exceptions import ServiceUnavailable
from users.models import User

logger = logging.getLogger(__name__)


def email_digest(purpose: str, email: str) -> str:
    """A cache key part that does not reveal the address."""
    return salted_hmac(purpose, User.objects.normalize_email(email), algorithm="sha256").hexdigest()


class FailClosedMixin:
    def allow_request(self, request, view) -> bool:
        try:
            return super().allow_request(request, view)
        except (RedisError, OSError) as error:
            logger.exception("Throttle storage is not available")
            raise ServiceUnavailable("Try again in a moment.") from error


class AuthThrottle(FailClosedMixin, ScopedRateThrottle):
    """Requests per client address."""


class FailedLoginThrottle(FailClosedMixin, SimpleRateThrottle):
    """Failed sign-ins per e-mail address, whatever the client address.

    It slows down guessing from many addresses. The price: somebody who knows an address
    can use up its allowance and keep the owner out until the window passes. So only
    failures count, the window is short, and a password reset clears the counter.
    The same applies to addresses without an account, which therefore reveals nothing.
    """

    scope = "login_failures"

    @staticmethod
    def key_for(email: str) -> str:
        return f"throttle_login_failures_{email_digest('login-failures', email)}"

    def get_cache_key(self, request, view) -> str | None:
        email = request.data.get("email") if isinstance(request.data, Mapping) else None
        return self.key_for(email) if isinstance(email, str) and email else None

    def refund(self) -> None:
        """The attempt recorded by `allow_request` succeeded: do not count it."""
        if not getattr(self, "key", None):
            return
        history = cache.get(self.key, [])
        if self.now in history:
            history.remove(self.now)
            cache.set(self.key, history, self.duration)


def forget_failed_logins(email: str) -> None:
    cache.delete(FailedLoginThrottle.key_for(email))
