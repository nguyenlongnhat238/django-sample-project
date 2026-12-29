from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from PIL import Image

from users.models import OneTimeToken, SocialAccount, User
from users.tests.factories import a_password

ME = "/api/v1/users/me"


def picture(name="me.png", size=(8, 8)) -> SimpleUploadedFile:
    data = BytesIO()
    Image.new("RGB", size).save(data, "PNG")
    return SimpleUploadedFile(name, data.getvalue(), content_type="image/png")


def patch(client, django_capture_on_commit_callbacks, data, **kwargs):
    with django_capture_on_commit_callbacks(execute=True):
        return client.patch(ME, data, **kwargs)


def test_me(client, user, sign_in):
    sign_in(user)
    assert client.get(ME).json() == {
        "id": user.pk,
        "email": "user@example.com",
        "name": "User",
        "avatar": None,
    }
    response = client.patch(ME, {"name": "Renamed", "email": "x@example.com", "is_staff": True})
    assert response.status_code == 200
    user.refresh_from_db()
    assert (user.name, user.email, user.is_staff) == ("Renamed", "user@example.com", False)
    assert client.put(ME, {}).status_code == 405


def test_avatar_is_renamed_replaced_and_removed(
    client, user, sign_in, django_capture_on_commit_callbacks
):
    sign_in(user)
    run = django_capture_on_commit_callbacks
    assert patch(client, run, {"avatar": picture()}, format="multipart").status_code == 200
    user.refresh_from_db()
    first = user.avatar.name
    assert first.startswith("avatars/") and "me" not in first

    patch(client, run, {"avatar": picture()}, format="multipart")
    user.refresh_from_db()
    assert user.avatar.name != first
    assert not user.avatar.storage.exists(first)

    second = user.avatar.name
    assert patch(client, run, {"avatar": None}).json()["avatar"] is None
    assert not user.avatar.storage.exists(second)


@pytest.mark.parametrize(
    "upload",
    [
        SimpleUploadedFile("fake.png", b"not an image", content_type="image/png"),
        picture("page.html"),
        picture("wide.png", size=(5000, 1)),
    ],
    ids=["not-an-image", "wrong-extension", "too-wide"],
)
def test_avatar_is_validated(client, user, sign_in, upload):
    upload.seek(0)
    sign_in(user)
    response = client.patch(ME, {"avatar": upload}, format="multipart")
    assert response.status_code == 400
    assert response.json()["errors"]["avatar"]


def test_avatar_size_limit(client, user, sign_in, settings):
    settings.AVATAR_MAX_BYTES = 10
    sign_in(user)
    assert client.patch(ME, {"avatar": picture()}, format="multipart").status_code == 400


def test_create_superuser_and_natural_key(db, monkeypatch):
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", a_password())
    call_command("createsuperuser", interactive=False, email="Boss@Example.com", name="Boss")
    boss = User.objects.get_by_natural_key("BOSS@example.com")
    assert boss.is_superuser and boss.is_active and boss.activated_at
    assert (str(boss), boss.get_full_name(), boss.get_short_name()) == (
        "boss@example.com",
        "Boss",
        "Boss",
    )


def test_an_address_is_required(db):
    with pytest.raises(ValueError):
        User.objects.create_user("  ")


def test_model_names(user):
    link = SocialAccount(user=user, provider="google", subject="1")
    mail = OneTimeToken(user=user, purpose="activation")
    assert str(link) == "google:1"
    assert str(mail) == f"activation for user {user.pk}"


def test_admin_pages(client, staff, user):
    client.force_login(staff)
    SocialAccount.objects.create(user=user, provider="google", subject="1")
    for path in ["", "add/", f"{user.pk}/change/", "?q=user"]:
        assert client.get(f"/admin/users/user/{path}").status_code == 200

    data = {
        "email": "Added@Example.com",
        "name": "Added",
        "usable_password": "false",
        "social_accounts-TOTAL_FORMS": 0,
        "social_accounts-INITIAL_FORMS": 0,
    }
    response = client.post("/admin/users/user/add/", data, format="multipart")
    assert response.status_code == 302
    assert User.objects.filter(email="added@example.com").exists()
