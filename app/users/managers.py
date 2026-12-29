from datetime import datetime

from django.contrib.auth.models import BaseUserManager
from django.db import models
from django.db.models import Q

# The owner never proved the e-mail address. A disabled account has an activation date,
# and staff accounts are managed by administrators only.
PENDING = Q(activated_at__isnull=True, is_active=False, is_staff=False)


class UserQuerySet(models.QuerySet):
    def pending(self):
        return self.filter(PENDING)

    def can_reset_password(self):
        return self.filter(Q(is_active=True) | PENDING)

    def never_activated(self, registered_before: datetime):
        """Pending accounts old enough to be purged."""
        return self.pending().filter(last_login__isnull=True, created_at__lt=registered_before)


class UserManager(BaseUserManager.from_queryset(UserQuerySet)):
    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email: str | None) -> str:
        """E-mail addresses are compared without case, so store them in lower case."""
        return (email or "").strip().lower()

    def get_by_natural_key(self, email: str):
        return self.get(email=self.normalize_email(email))

    def create_user(self, email: str, password: str | None = None, **fields):
        email = self.normalize_email(email)
        if not email:
            raise ValueError("An e-mail address is required.")
        user = self.model(email=email, **fields)
        if password is None:
            user.set_unusable_password()
        else:
            user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **fields):
        fields |= {"is_staff": True, "is_superuser": True, "is_active": True}
        return self.create_user(email, password, **fields)
