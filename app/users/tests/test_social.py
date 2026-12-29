"""Social sign-in with the network replaced: no request leaves the test run."""

import secrets
import time
from types import SimpleNamespace

import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa

from users import services, social
from users.models import SocialAccount, User
from users.tests.factories import UserFactory, a_password

GOOGLE = "/api/v1/auth/social/google"
FACEBOOK = "/api/v1/auth/social/facebook"
ACTIVATE = "/api/v1/auth/activate"


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def google(db, settings, monkeypatch, signing_key):
    """Return a function that builds the body a client would send."""
    settings.GOOGLE_CLIENT_ID = "client.apps.example.com"
    published = SimpleNamespace(key=signing_key.public_key())
    keys = SimpleNamespace(get_signing_key_from_jwt=lambda raw: published)
    monkeypatch.setattr(social, "_google_keys", lambda: keys)

    def body(key=None, **claims) -> dict:
        now = int(time.time())
        payload = {
            "iss": "https://accounts.google.com",
            "aud": settings.GOOGLE_CLIENT_ID,
            "sub": "google-1",
            "iat": now,
            "exp": now + 60,
            "email": "Person@Example.com",
            "hd": "example.com",
            "email_verified": True,
            "name": "Google Person",
        } | claims
        return dict(id_token=jwt.encode(payload, key or signing_key, algorithm="RS256"))

    return body


def test_google_creates_an_active_account_once(client, db, google):
    first = client.post(GOOGLE, google())
    assert first.status_code == 200
    assert set(first.json()) == {"access", "refresh"}
    assert client.post(GOOGLE, google()).status_code == 200
    user = User.objects.get()
    assert (user.email, user.name, user.is_active) == (
        "person@example.com",
        "Google Person",
        True,
    )
    assert not user.has_usable_password()
    assert user.last_login


def test_google_links_a_verified_address_to_an_active_account(client, google):
    user = UserFactory(email="person@example.com")
    assert client.post(GOOGLE, google()).status_code == 200
    assert SocialAccount.objects.get().user == user


@pytest.mark.parametrize(
    ("claims", "staff"),
    [({"hd": None}, False), ({}, True)],
    ids=["google-not-authoritative", "staff-account"],
)
def test_google_refuses_to_link(client, google, claims, staff):
    UserFactory(email="person@example.com", is_staff=staff)
    response = client.post(GOOGLE, google(**claims))
    assert response.status_code == 409
    assert "password" in response.json()["message"]
    assert not SocialAccount.objects.exists()


def test_gmail_is_authoritative_without_hd(client, google):
    UserFactory(email="person@gmail.com")
    assert client.post(GOOGLE, google(email="person@gmail.com", hd=None)).status_code == 200


def test_google_needs_a_verified_address(client, db, google):
    assert client.post(GOOGLE, google(email_verified=False)).status_code == 401
    assert not User.objects.exists()


def test_google_takes_over_a_pending_account(client, google, login):
    attacker = UserFactory(email="person@example.com", name="Attacker", is_active=False)
    SocialAccount.objects.create(user=attacker, provider="facebook", subject="attacker")
    services.issue_token(attacker, "activation")

    assert client.post(GOOGLE, google(hd=None)).status_code == 200

    user = User.objects.get()
    assert (user.is_active, user.name) == (True, "Google Person")
    assert not user.has_usable_password()
    assert not user.one_time_tokens.exists()
    assert [link.provider for link in user.social_accounts.all()] == ["google"]
    assert login(user.email).status_code == 401


def test_facebook_identity_of_an_attacker_is_dropped_by_reset(client, db, graph, mails, login):
    graph["me"]["email"] = "victim@example.com"
    assert facebook(client, mails).status_code == 202
    link = mails.last_token()
    # The owner of the mailbox has no access to that Facebook account.
    wrong = client.post(ACTIVATE, {"token": link, "password": a_password()})
    assert wrong.status_code == 400
    with mails.run():
        client.post("/api/v1/auth/password/forgot", {"email": "victim@example.com"})
    data = {"token": mails.last_token(), "new_password": a_password()}
    assert client.post("/api/v1/auth/password/reset", data).status_code == 200
    assert login("victim@example.com").status_code == 200
    assert not SocialAccount.objects.exists()
    assert facebook(client).status_code == 409


@pytest.mark.parametrize(
    "profile", ["another-person", "invalid"], ids=["another-person", "invalid"]
)
def test_facebook_activation_needs_the_linked_identity(client, db, graph, mails, profile):
    facebook(client, mails)
    link = mails.last_token()
    saved = dict(graph["debug_token"]["data"])
    if profile == "invalid":
        graph["debug_token"] = {"data": {"is_valid": False}}
    else:
        graph["debug_token"] = {"data": saved | {"user_id": "fb-2"}}
        graph["me"]["id"] = "fb-2"
    response = client.post(ACTIVATE, {"token": link, "facebook_token": secrets.token_hex(8)})
    assert response.status_code == 400
    assert response.json()["errors"]["facebook_token"]

    # The link was not used up.
    graph["debug_token"] = {"data": saved}
    graph["me"]["id"] = "fb-1"
    response = client.post(ACTIVATE, {"token": link, "facebook_token": secrets.token_hex(8)})
    assert response.status_code == 200


def test_facebook_cannot_activate_a_password_account(client, db, graph):
    pending = UserFactory(email="person@example.com", is_active=False)
    SocialAccount.objects.create(user=pending, provider="facebook", subject="fb-1")
    link = services.issue_token(pending, "activation")
    body = {"token": link, "facebook_token": secrets.token_hex(8)}
    assert client.post(ACTIVATE, body).status_code == 400


def test_reset_keeps_the_links_of_an_active_account(client, db, google):
    client.post(GOOGLE, google())
    user = User.objects.get()
    link = services.issue_token(user, "password_reset")
    data = {"token": link, "new_password": a_password()}
    assert client.post("/api/v1/auth/password/reset", data).status_code == 200
    assert client.post(GOOGLE, google()).status_code == 200


def test_one_identity_per_provider(client, google):
    client.post(GOOGLE, google())
    assert client.post(GOOGLE, google(sub="google-2")).status_code == 409


def test_linked_account_that_was_disabled(client, google):
    client.post(GOOGLE, google())
    User.objects.update(is_active=False)
    assert client.post(GOOGLE, google()).status_code == 403


def test_identity_without_address(client, db, google):
    assert client.post(GOOGLE, google(email="")).status_code == 400


@pytest.mark.parametrize(
    "claims",
    [{"aud": "another-app"}, {"iss": "https://evil.example.com"}, {"exp": 1}],
    ids=["audience", "issuer", "expired"],
)
def test_google_token_is_verified(client, db, google, claims):
    assert client.post(GOOGLE, google(**claims)).status_code == 401
    assert not User.objects.exists()


def test_google_signature_is_verified(client, db, google):
    forged = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert client.post(GOOGLE, google(key=forged)).status_code == 401
    assert client.post(GOOGLE, dict(id_token="junk")).status_code == 401


def test_google_unreachable(client, db, google, monkeypatch):
    def fail(raw):
        raise jwt.PyJWKClientConnectionError("offline")

    monkeypatch.setattr(
        social, "_google_keys", lambda: SimpleNamespace(get_signing_key_from_jwt=fail)
    )
    assert client.post(GOOGLE, google()).status_code == 503


def test_google_key_client_is_reused():
    assert social._google_keys() is social._google_keys()


@pytest.mark.parametrize(("path", "field"), [(GOOGLE, "id_token"), (FACEBOOK, "access_token")])
def test_not_configured(client, db, path, field):
    response = client.post(path, {field: "anything"})
    assert response.status_code == 503
    assert "not configured" in response.json()["message"]


@pytest.fixture
def graph(settings, monkeypatch):
    """Answers of the Graph API. Change them to describe another situation."""
    settings.FACEBOOK_APP_ID = "1000"
    settings.FACEBOOK_APP_SECRET = secrets.token_hex(16)
    answers = {
        "debug_token": {"data": {"is_valid": True, "app_id": "1000", "user_id": "fb-1"}},
        "me": {"id": "fb-1", "name": "Face Person", "email": "person@example.com"},
    }

    def get(url, params, timeout):
        return SimpleNamespace(status_code=200, json=lambda: answers[url.rsplit("/", 1)[1]])

    monkeypatch.setattr(social.requests, "get", get)
    return answers


def facebook(client, mails=None):
    body = {"access_token": secrets.token_hex(8)}
    if mails is None:
        return client.post(FACEBOOK, body)
    with mails.run():
        return client.post(FACEBOOK, body)


def test_facebook_new_account_must_confirm_the_address(client, db, graph, mails):
    assert facebook(client, mails).status_code == 202
    assert not User.objects.get().is_active
    assert facebook(client).status_code == 403

    body = {"token": mails.last_token(), "facebook_token": secrets.token_hex(8)}
    assert client.post(ACTIVATE, body).status_code == 200
    response = facebook(client)
    assert response.status_code == 200
    assert "access" in response.json()


def test_facebook_never_links_by_address(client, user, graph):
    graph["me"]["email"] = user.email
    assert facebook(client).status_code == 409
    assert not SocialAccount.objects.exists()


@pytest.mark.parametrize(
    "data",
    [
        {"is_valid": False, "app_id": "1000", "user_id": "fb-1"},
        {"is_valid": True, "app_id": "2000", "user_id": "fb-1"},
        {"is_valid": True, "app_id": "1000", "user_id": "fb-2"},
        {},
    ],
    ids=["invalid", "other-app", "other-user", "empty"],
)
def test_facebook_token_is_verified(client, db, graph, data):
    graph["debug_token"] = {"data": data}
    assert facebook(client).status_code == 401
    assert not User.objects.exists()


@pytest.mark.parametrize("failure", ["timeout", "server-error"])
def test_facebook_unreachable(client, db, graph, monkeypatch, failure):
    def get(url, params, timeout):
        if failure == "timeout":
            raise requests.Timeout("slow")
        return SimpleNamespace(status_code=502)

    monkeypatch.setattr(social.requests, "get", get)
    assert facebook(client).status_code == 503
