import json
import logging
import os
import secrets
import subprocess
import sys

import pytest
from django.conf import settings
from django.db import DatabaseError
from redis import RedisError

from config.env import env_bool, env_int, env_list
from core import health
from core.exceptions import exception_handler, server_error
from core.logging import JsonFormatter


def test_live(client):
    assert client.get("/health/live").json() == {"status": "ok"}


def test_ready(client, db):
    assert client.get("/health/ready").json() == {
        "status": "ok",
        "database": "ok",
        "cache": "ok",
    }


def test_ready_reports_a_broken_database(client, monkeypatch):
    def fail():
        raise DatabaseError("down")

    monkeypatch.setattr(health.connection, "cursor", fail)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unavailable", "cache": "ok"}


def test_ready_reports_a_broken_cache(client, db, monkeypatch):
    def fail(*args, **kwargs):
        raise RedisError("down")

    monkeypatch.setattr(health.cache, "set", fail)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["cache"] == "unavailable"


@pytest.mark.parametrize(
    ("method", "path", "code", "status"),
    [
        ("get", "/api/v1/nothing", 404, "Not Found"),
        ("get", "/api/v1/users/me", 401, "Unauthorized"),
        ("put", "/api/v1/categories", 405, "Method Not Allowed"),
    ],
)
def test_errors_have_one_shape(client, db, method, path, code, status):
    response = getattr(client, method)(path)
    assert response.status_code == code
    body = response.json()
    assert (body["code"], body["status"]) == (code, status)
    assert body["message"]
    assert "errors" not in body


def test_unexpected_errors_hide_their_detail(rf):
    response = exception_handler(RuntimeError("internal detail"), {})
    assert response.status_code == 500
    assert "internal detail" not in str(response.data)
    assert json.loads(server_error(rf.get("/")).content)["code"] == 500


@pytest.mark.parametrize(("size", "expected"), [("5", 5), ("1000", 100), ("junk", 10)])
def test_page_size_is_limited(client, db, size, expected):
    from articles.tests.factories import CategoryFactory

    CategoryFactory.create_batch(101)
    response = client.get(f"/api/v1/categories?page_size={size}")
    assert len(response.json()["results"]) == expected


def test_schema_and_docs(client, db):
    assert client.get("/api/schema").status_code == 200
    assert client.get("/api/docs").status_code == 200


def test_cors_only_for_listed_origins(client, settings):
    settings.CORS_ALLOWED_ORIGINS = ["https://app.example.com"]
    allowed = client.options("/api/v1/categories", HTTP_ORIGIN="https://app.example.com")
    other = client.options("/api/v1/categories", HTTP_ORIGIN="https://evil.example.com")
    assert allowed["Access-Control-Allow-Origin"] == "https://app.example.com"
    assert "Access-Control-Allow-Origin" not in other


def test_json_formatter():
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "a %s", ("b",), sys.exc_info())
    entry = json.loads(JsonFormatter().format(record))
    assert entry["message"] == "a b"
    assert "boom" in entry["exception"]


def test_env_helpers(monkeypatch):
    monkeypatch.setenv("SAMPLE_FLAG", "Yes")
    monkeypatch.setenv("SAMPLE_LIST", " a, ,b ")
    monkeypatch.setenv("SAMPLE_NUMBER", "")
    assert env_bool("SAMPLE_FLAG") is True
    assert env_list("SAMPLE_LIST") == ["a", "b"]
    assert env_int("SAMPLE_NUMBER", 7) == 7


def production_values() -> dict:
    return {
        "SECRET_KEY": secrets.token_urlsafe(64),
        "ALLOWED_HOSTS": "example.com",
        "POSTGRES_DB": "django",
        "POSTGRES_USER": "django",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(16),
        "POSTGRES_HOST": "db",
        "REDIS_PASSWORD": secrets.token_urlsafe(16),
        "ACTIVATION_URL": "https://example.com/activate",
        "PASSWORD_RESET_URL": "https://example.com/reset-password",
    }


def load_production(values: dict, code: str = "") -> subprocess.CompletedProcess:
    environment = {"PATH": os.environ["PATH"], "PYTHONPATH": str(settings.BASE_DIR)} | values
    code = code or "import config.settings.prod as s; print(s.DEBUG, s.ALLOWED_HOSTS)"
    return subprocess.run(
        [sys.executable, "-c", code], env=environment, capture_output=True, text=True, check=False
    )


def test_production_settings_load():
    result = load_production(production_values())
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("False ['example.com'")


@pytest.mark.parametrize("name", sorted(production_values()))
def test_production_refuses_to_start_without(name):
    values = production_values()
    del values[name]
    result = load_production(values)
    assert result.returncode != 0
    assert name in result.stderr


def test_production_refuses_a_short_key():
    result = load_production(production_values() | {"SECRET_KEY": secrets.token_urlsafe(8)})
    assert "at least 50" in result.stderr


@pytest.mark.parametrize("name", ["ACTIVATION_URL", "PASSWORD_RESET_URL"])
def test_production_refuses_plain_http_links(name):
    result = load_production(production_values() | {name: "http://example.com/x"})
    assert result.returncode != 0
    assert f"{name} must be an https URL" in result.stderr


def test_production_does_not_opt_the_whole_domain_into_hsts():
    code = (
        "import config.settings.prod as s;"
        "print(s.SECURE_HSTS_INCLUDE_SUBDOMAINS, s.SECURE_HSTS_PRELOAD, s.SILENCED_SYSTEM_CHECKS)"
    )
    result = load_production(production_values(), code)
    assert result.stdout.strip() == "False False ['security.W005', 'security.W021']"
