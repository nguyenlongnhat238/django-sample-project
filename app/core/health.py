"""Probes for Docker, load balancers and Kubernetes."""

import logging

from django.core.cache import cache
from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from redis import RedisError

logger = logging.getLogger(__name__)


@require_safe
@never_cache
def live(request: HttpRequest) -> JsonResponse:
    """The process answers. Does not touch any dependency."""
    return JsonResponse({"status": "ok"})


def _database_answers() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        logger.exception("Readiness check: database")
        return False
    return True


def _cache_answers() -> bool:
    try:
        cache.set("health:ready", "ok", timeout=10)
        return cache.get("health:ready") == "ok"
    except RedisError, OSError:
        logger.exception("Readiness check: cache")
        return False


@require_safe
@never_cache
def ready(request: HttpRequest) -> JsonResponse:
    """The app can serve traffic: the database and the cache answer."""
    checks = {"database": _database_answers(), "cache": _cache_answers()}
    healthy = all(checks.values())
    body = {"status": "ok" if healthy else "error"}
    body |= {name: "ok" if ok else "unavailable" for name, ok in checks.items()}
    return JsonResponse(body, status=200 if healthy else 503)
