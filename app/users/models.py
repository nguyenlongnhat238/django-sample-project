from pathlib import PurePosixPath
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from core.models import TimeStampedModel
from users.managers import UserManager
from users.validators import AVATAR_VALIDATORS


def avatar_path(instance, filename: str) -> str:
    # The name chosen by the client is never used.
    return f"avatars/{uuid4().hex}{PurePosixPath(filename).suffix.lower()}"


class User(AbstractBaseUser, PermissionsMixin, TimeStampedModel):
    email = models.EmailField("e-mail address", unique=True)
    name = models.CharField(max_length=150)
    avatar = models.ImageField(upload_to=avatar_path, blank=True, validators=AVATAR_VALIDATORS)
    is_active = models.BooleanField("active", default=True)
    is_staff = models.BooleanField("staff status", default=False)
    # Set once, so that a disabled account is not mistaken for one that was never confirmed.
    activated_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["name"]

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(Lower("email"), name="users_user_email_ci_unique"),
        ]

    def __str__(self) -> str:
        return self.email

    def clean(self) -> None:
        super().clean()
        self.email = UserManager.normalize_email(self.email)

    def save(self, *args, **kwargs) -> None:
        self.email = UserManager.normalize_email(self.email)
        if self.is_active and self.activated_at is None:
            self.activated_at = timezone.now()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "activated_at"}
        super().save(*args, **kwargs)

    @property
    def is_pending(self) -> bool:
        """Signed up, but the e-mail address was never proven."""
        return not (self.is_active or self.is_staff or self.activated_at)

    def get_full_name(self) -> str:
        return self.name

    def get_short_name(self) -> str:
        return self.name


class SocialAccount(TimeStampedModel):
    class Provider(models.TextChoices):
        GOOGLE = "google", "Google"
        FACEBOOK = "facebook", "Facebook"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="social_accounts"
    )
    provider = models.CharField(max_length=20, choices=Provider)
    subject = models.CharField(max_length=255)  # the user id at the provider

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "subject"], name="users_social_provider_subject_unique"
            ),
            models.UniqueConstraint(
                fields=["user", "provider"], name="users_social_user_provider_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider}:{self.subject}"


class OneTimeToken(TimeStampedModel):
    """A link sent by e-mail. Only the digest is stored."""

    class Purpose(models.TextChoices):
        ACTIVATION = "activation", "Activation"
        PASSWORD_RESET = "password_reset", "Password reset"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="one_time_tokens"
    )
    purpose = models.CharField(max_length=20, choices=Purpose)
    digest = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["expires_at"], name="users_token_expires_idx")]

    def __str__(self) -> str:
        return f"{self.purpose} for user {self.user_id}"
