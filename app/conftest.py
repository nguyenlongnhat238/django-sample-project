import functools
import re
import secrets

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from articles.tests.factories import ArticleFactory, CategoryFactory
from users.tests.factories import UserFactory, a_password


@functools.cache
def another_password() -> str:
    return secrets.token_urlsafe(16)


@pytest.fixture(autouse=True)
def clear_cache():
    """Throttle counters live in the cache."""
    cache.clear()


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def user(db):
    return UserFactory(email="user@example.com", name="User")


@pytest.fixture
def other_user(db):
    return UserFactory(email="other@example.com", name="Other")


@pytest.fixture
def staff(db):
    return UserFactory(email="staff@example.com", is_staff=True, is_superuser=True)


@pytest.fixture
def category(db):
    return CategoryFactory(name="Guides", slug="guides")


@pytest.fixture
def draft(user, category):
    return ArticleFactory(author=user, category=category, title="My draft")


@pytest.fixture
def published(user, category):
    return ArticleFactory(author=user, category=category, title="Hello world", published=True)


@pytest.fixture
def login(client):
    def do(email: str, raw: str | None = None):
        return client.post("/api/v1/auth/login", {"email": email, "password": raw or a_password()})

    return do


@pytest.fixture
def sign_in(client, login):
    """Put the access token of the user on the client and return the token pair."""

    def do(user) -> dict:
        pair = login(user.email).json()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {pair['access']}")
        return pair

    return do


@pytest.fixture
def mails(mailoutbox, django_capture_on_commit_callbacks):
    """Run the work queued for after the commit, as a real request would."""

    class Outbox:
        messages = mailoutbox

        def run(self):
            return django_capture_on_commit_callbacks(execute=True)

        def last_token(self) -> str:
            return re.search(r"Token: (\S+)", mailoutbox[-1].body).group(1)

    return Outbox()
