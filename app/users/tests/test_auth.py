from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone
from redis import RedisError
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from conftest import another_password
from users import services, tasks
from users.models import OneTimeToken, User
from users.tests.factories import UserFactory, a_password

AUTH = "/api/v1/auth"


def register(client, mails, email="new@example.com", **fields):
    data = {"email": email, "name": "New", "password": a_password()} | fields
    with mails.run():
        return client.post(f"{AUTH}/register", data)


def activate(client, link, raw=None):
    return client.post(f"{AUTH}/activate", {"token": link, "password": raw or a_password()})


def test_register_then_activate(client, db, mails, login):
    response = register(client, mails, "New@Example.com")
    assert response.status_code == 201
    user = User.objects.get()
    assert (user.email, user.is_active, user.activated_at) == ("new@example.com", False, None)
    message = mails.messages[0]
    assert message.to == ["new@example.com"]
    assert message.alternatives[0].mimetype == "text/html"
    assert login(user.email).status_code == 401

    activation = mails.last_token()
    assert not OneTimeToken.objects.filter(digest=activation).exists()
    assert activate(client, activation).status_code == 200
    assert login("NEW@example.com").status_code == 200
    # Single use.
    assert activate(client, activation).status_code == 400


@pytest.mark.parametrize("state", ["new", "pending", "active", "disabled"])
def test_register_answers_the_same_for_every_address(client, db, mails, state, monkeypatch):
    if state != "new":
        existing = UserFactory(email="new@example.com", name="Owner", is_active=state != "pending")
        if state == "disabled":
            User.objects.filter(pk=existing.pk).update(is_active=False)
    hashed = []
    real = services.make_password
    monkeypatch.setattr(services, "make_password", lambda raw: hashed.append(raw) or real(raw))

    response = register(client, mails, "NEW@example.com", password=another_password())

    assert response.status_code == 201
    assert response.json() == {"detail": "Check your mailbox to finish signing up."}
    assert hashed == [another_password()]
    user = User.objects.get()
    expected = {
        "new": ["Activate your account"],
        "pending": ["Activate your account"],
        "active": ["You already have an account"],
        "disabled": [],
    }
    assert [m.subject for m in mails.messages] == expected[state]
    if state != "new":
        # An existing account is never overwritten.
        assert user.name == "Owner"
        assert user.check_password(a_password())


def test_register_loses_a_race_cleanly(user, monkeypatch, mails):
    monkeypatch.setattr(User.objects, "filter", lambda **kwargs: User.objects.none())
    with mails.run():
        services.register(email=user.email, name="Again", raw_password=another_password())
    monkeypatch.undo()
    assert User.objects.count() == 1


def test_register_checks_the_password_rules(client, db, mails):
    response = register(client, mails, password="123")
    assert response.status_code == 400
    assert response.json()["errors"]["password"]
    assert not User.objects.exists()


def test_register_succeeds_when_the_queue_is_down(client, db, mails, monkeypatch):
    def fail(*args):
        raise OSError("broker down")

    monkeypatch.setattr(tasks.send_activation_email, "delay", fail)
    assert register(client, mails).status_code == 201


def test_database_refuses_the_same_address_in_another_case(user):
    with pytest.raises(IntegrityError):
        User.objects.bulk_create([User(email="User@Example.com", name="Copy")])


def test_expired_activation_link(client, db, mails):
    register(client, mails)
    OneTimeToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    response = activate(client, mails.last_token())
    assert response.json()["errors"]["token"] == [services.BAD_LINK]


def test_activation_link_cannot_revive_a_disabled_account(client, user):
    link = services.issue_token(user, OneTimeToken.Purpose.ACTIVATION)
    user.is_active = False
    user.save()
    assert activate(client, link).status_code == 400


def test_resend_activation_replaces_the_old_link(client, db, mails, settings):
    settings.MAIL_COOLDOWN_SECONDS = 0
    register(client, mails)
    first = mails.last_token()
    with mails.run():
        client.post(f"{AUTH}/resend-activation", {"email": "new@example.com"})
    assert len(mails.messages) == 2
    assert activate(client, first).status_code == 400
    assert activate(client, mails.last_token()).status_code == 200


@pytest.mark.parametrize(
    ("path", "setup"),
    [("resend-activation", "register"), ("register", "register"), ("password/forgot", "user")],
)
def test_cooldown_keeps_the_first_link_working(client, db, mails, path, setup):
    if setup == "register":
        register(client, mails)
    else:
        UserFactory(email="new@example.com")
    body = {"email": "New@example.com", "name": "New", "password": a_password()}
    with mails.run():
        first = client.post(f"{AUTH}/{path}", body)
        second = client.post(f"{AUTH}/{path}", body)
    assert (second.status_code, second.content) == (first.status_code, first.content)
    assert len(mails.messages) == 1
    link = mails.last_token()
    if setup == "register":
        assert activate(client, link).status_code == 200
    else:
        data = {"token": link, "new_password": another_password()}
        assert client.post(f"{AUTH}/password/reset", data).status_code == 200


def test_cooldown_applies_to_unknown_addresses(client, db, mails, monkeypatch):
    queued = []
    monkeypatch.setattr(tasks.send_password_reset_email, "delay", queued.append)
    with mails.run():
        for _ in range(3):
            client.post(f"{AUTH}/password/forgot", {"email": "no@example.com"})
    assert queued == [None]


def test_a_new_account_gets_its_mail_despite_the_cooldown(client, db, mails):
    with mails.run():
        client.post(f"{AUTH}/resend-activation", {"email": "new@example.com"})
    register(client, mails)
    assert len(mails.messages) == 1


@pytest.mark.parametrize("path", ["register", "resend-activation", "password/forgot"])
def test_mails_to_unconfirmed_addresses_carry_no_chosen_name(client, db, mails, path):
    UserFactory(email="new@example.com", name="Visit evil.example.com", is_active=False)
    body = {"email": "new@example.com", "name": "Visit evil.example.com", "password": a_password()}
    with mails.run():
        client.post(f"{AUTH}/{path}", body)
    message = mails.messages[0]
    assert "evil" not in message.body + message.alternatives[0].content


@pytest.mark.parametrize("path", ["resend-activation", "password/forgot"])
def test_answers_do_not_reveal_accounts(client, user, mails, path):
    UserFactory(email="pending@example.com", is_active=False)
    disabled = UserFactory(email="disabled@example.com")
    User.objects.filter(pk=disabled.pk).update(is_active=False)
    addresses = [user.email, "pending@example.com", "disabled@example.com", "no@example.com"]
    with mails.run():
        answers = [client.post(f"{AUTH}/{path}", {"email": address}) for address in addresses]
    assert {(a.status_code, a.content) for a in answers} == {(200, answers[0].content)}
    expected = ["pending@example.com"]
    if path == "password/forgot":
        expected.insert(0, user.email)
    assert [m.to[0] for m in mails.messages] == expected


def test_password_reset(client, user, mails, sign_in, login):
    pair = sign_in(user)
    client.credentials()
    with mails.run():
        client.post(f"{AUTH}/password/forgot", {"email": user.email})
    link = mails.last_token()

    weak = client.post(f"{AUTH}/password/reset", {"token": link, "new_password": "123"})
    assert weak.json()["errors"]["new_password"]

    data = {"token": link, "new_password": another_password()}
    assert client.post(f"{AUTH}/password/reset", data).status_code == 200
    assert client.post(f"{AUTH}/password/reset", data).status_code == 400
    assert login(user.email).status_code == 401
    assert login(user.email, another_password()).status_code == 200
    assert client.post(f"{AUTH}/refresh", {"refresh": pair["refresh"]}).status_code == 401


def test_reset_link_of_a_disabled_account(client, user):
    link = services.issue_token(user, OneTimeToken.Purpose.PASSWORD_RESET)
    User.objects.filter(pk=user.pk).update(is_active=False)
    data = {"token": link, "new_password": another_password()}
    assert client.post(f"{AUTH}/password/reset", data).status_code == 400


def test_password_change_revokes_tokens(client, user, sign_in, login):
    pair = sign_in(user)
    wrong = client.post(
        f"{AUTH}/password/change",
        {"current_password": another_password(), "new_password": another_password()},
    )
    assert wrong.json()["errors"]["current_password"]

    response = client.post(
        f"{AUTH}/password/change",
        {"current_password": a_password(), "new_password": another_password()},
    )
    assert response.status_code == 204
    assert client.get("/api/v1/users/me").status_code == 401
    client.credentials()
    assert client.post(f"{AUTH}/refresh", {"refresh": pair["refresh"]}).status_code == 401
    assert login(user.email, another_password()).status_code == 200


def test_login_failures_look_the_same(user, login):
    pending = UserFactory(is_active=False)
    answers = [
        login("nobody@example.com"),
        login(user.email, another_password()),
        login(pending.email),
    ]
    assert {(a.status_code, a.json()["message"]) for a in answers} == {
        (401, "No active account found with the given credentials")
    }
    assert answers[0]["WWW-Authenticate"].startswith("Bearer")


def test_login_hashes_even_without_an_account(db, login, monkeypatch):
    calls = []
    monkeypatch.setattr(User, "set_password", lambda self, raw: calls.append(raw))
    login("nobody@example.com")
    assert calls == [a_password()]


def test_overlong_password_is_refused_before_hashing(db, login):
    assert login("nobody@example.com", "x" * 129).status_code == 400


def test_stale_authorization_header_does_not_block_login(client, user, login):
    client.credentials(HTTP_AUTHORIZATION="Bearer junk")
    assert login(user.email).status_code == 200


def test_refresh_rotates_and_logout_revokes(client, user, sign_in):
    pair = sign_in(user)
    rotated = client.post(f"{AUTH}/refresh", {"refresh": pair["refresh"]})
    assert rotated.status_code == 200
    assert client.post(f"{AUTH}/refresh", {"refresh": pair["refresh"]}).status_code == 401
    newest = {"refresh": rotated.json()["refresh"]}
    assert client.post(f"{AUTH}/logout", newest).status_code == 200
    assert client.post(f"{AUTH}/refresh", newest).status_code == 401


def test_refresh_of_a_deleted_user(client, user, sign_in):
    pair = sign_in(user)
    client.credentials()
    user.delete()
    assert client.post(f"{AUTH}/refresh", {"refresh": pair["refresh"]}).status_code == 401
    assert client.post(f"{AUTH}/refresh", {"refresh": "junk"}).status_code == 401


def test_auth_endpoints_are_throttled(client, db, monkeypatch, login):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "2/min"})
    codes = [login("nobody@example.com").status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_throttle_ignores_a_forged_address(client, db, monkeypatch):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "1/min"})
    codes = [
        client.post(f"{AUTH}/login", {}, HTTP_X_FORWARDED_FOR=address).status_code
        for address in ("192.0.2.1", "192.0.2.2")
    ]
    assert codes == [400, 429]


def test_purge_removes_only_stale_data(user, sign_in):
    sign_in(user)
    OutstandingToken.objects.update(expires_at=timezone.now() - timedelta(days=1))
    stale, fresh = UserFactory.create_batch(2, is_active=False)
    disabled = UserFactory()
    User.objects.filter(pk=disabled.pk).update(is_active=False)
    old = timezone.now() - timedelta(days=30)
    User.objects.filter(pk__in=[stale.pk, disabled.pk, user.pk]).update(created_at=old)
    services.issue_token(fresh, OneTimeToken.Purpose.ACTIVATION)
    OneTimeToken.objects.update(expires_at=old)

    tasks.purge_stale_data.delay()
    tasks.purge_stale_data.delay()

    assert set(User.objects.all()) == {user, fresh, disabled}
    assert not OutstandingToken.objects.exists()
    assert not OneTimeToken.objects.exists()


@pytest.mark.parametrize("task", [tasks.send_activation_email, tasks.send_password_reset_email])
def test_mail_tasks_ignore_unknown_users(db, mailoutbox, task):
    task.delay(None)
    task.delay(12345)
    assert not mailoutbox


def attacker_signs_up(client, mails):
    """Someone registers with an address that is not theirs."""
    register(client, mails, "victim@example.com", password=another_password())
    return mails.last_token()


def test_the_owner_cannot_be_tricked_into_activating(client, db, mails, login):
    link = attacker_signs_up(client, mails)
    # The owner has the mail, but not the password the attacker chose.
    wrong = activate(client, link)
    assert wrong.status_code == 400
    assert wrong.json()["errors"]["password"]
    assert client.post(f"{AUTH}/activate", {"token": link}).status_code == 400
    assert not User.objects.get().is_active
    # A wrong proof does not use up the link.
    assert activate(client, link, another_password()).status_code == 200


def test_owner_takes_over_through_password_reset(client, db, mails, login):
    link = attacker_signs_up(client, mails)
    with mails.run():
        client.post(f"{AUTH}/password/forgot", {"email": "victim@example.com"})
    data = {"token": mails.last_token(), "new_password": a_password()}
    assert client.post(f"{AUTH}/password/reset", data).status_code == 200

    user = User.objects.get()
    assert (user.is_active, user.name) == (True, "victim")
    assert not user.one_time_tokens.exists()
    assert login("victim@example.com").status_code == 200
    assert login("victim@example.com", another_password()).status_code == 401
    assert activate(client, link, another_password()).status_code == 400


def test_reset_does_not_open_a_pending_staff_account(client, db, mails):
    UserFactory(email="hidden@example.com", is_active=False, is_staff=True)
    with mails.run():
        client.post(f"{AUTH}/password/forgot", {"email": "hidden@example.com"})
    assert not mails.messages


def test_failed_logins_are_limited_per_address(client, user, login, monkeypatch):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "login_failures", "3/hour")
    for address in ("192.0.2.1", "192.0.2.2", "192.0.2.3"):
        client.defaults["REMOTE_ADDR"] = address
        assert login("USER@example.com", another_password()).status_code == 401
    client.defaults["REMOTE_ADDR"] = "192.0.2.4"
    assert login(user.email).status_code == 429
    assert login("other@example.com").status_code == 401


def test_successful_logins_are_not_counted(user, login, monkeypatch):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "login_failures", "2/hour")
    assert [login(user.email).status_code for _ in range(5)] == [200] * 5


def test_password_reset_clears_the_failed_logins(client, user, mails, login, monkeypatch):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "login_failures", "1/hour")
    login(user.email, another_password())
    assert login(user.email).status_code == 429
    with mails.run():
        client.post(f"{AUTH}/password/forgot", {"email": user.email})
    with mails.run():
        data = {"token": mails.last_token(), "new_password": another_password()}
        client.post(f"{AUTH}/password/reset", data)
    assert login(user.email, another_password()).status_code == 200


def test_blocked_clients_do_not_fill_the_address_counter(user, login, monkeypatch, client):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "1/min"})
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "login_failures", "2/hour")
    for _ in range(5):
        login(user.email, another_password())
    client.defaults["REMOTE_ADDR"] = "192.0.2.9"
    assert login(user.email).status_code == 200


@pytest.mark.parametrize("body", [[], {"email": ["a"]}, {}])
def test_login_with_an_odd_body(client, db, body):
    assert client.post(f"{AUTH}/login", body).status_code == 400


@pytest.mark.parametrize(
    ("path", "body"),
    [("login", {"email": "user@example.com"}), ("password/forgot", {"email": "a@example.com"})],
)
def test_redis_outage_gives_503(client, db, monkeypatch, caplog, path, body):
    def fail(*args, **kwargs):
        raise RedisError("down")

    monkeypatch.setattr(SimpleRateThrottle.cache, "get", fail)
    response = client.post(f"{AUTH}/{path}", body)
    assert response.status_code == 503
    assert response.json()["status"] == "Service Unavailable"
    assert "Throttle storage is not available" in caplog.text


@pytest.mark.parametrize("path", ["login", "register", "password/forgot"])
def test_nul_bytes_are_refused(client, db, path):
    body = {"email": "a\x00@example.com", "name": "a\x00", "password": "b\x00" * 8}
    assert client.post(f"{AUTH}/{path}", body).status_code == 400
