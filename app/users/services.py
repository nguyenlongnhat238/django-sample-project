"""Business rules of the accounts. Views only read the input and call these."""

import hashlib
import logging
import secrets
from datetime import timedelta
from functools import partial

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import update_last_login
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from core.exceptions import Conflict, ServiceError
from users import tasks
from users.models import OneTimeToken, SocialAccount, User
from users.social import Identity
from users.throttling import email_digest, forget_failed_logins

logger = logging.getLogger(__name__)

EMAIL_TAKEN = "An account with this e-mail address already exists."
BAD_LINK = "The link is not valid or has expired."
WRONG_PROOF = (
    "This is not the password chosen at sign-up. If you do not know it, reset your password."
)

Purpose = OneTimeToken.Purpose


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _mail_allowed(kind: str, email: str) -> bool:
    """One mail of a kind per address and cooldown, whether or not the account exists.

    A second request then cannot replace the link that is already on its way.
    """
    key = f"mail-cooldown:{kind}:{email_digest('mail-cooldown', email)}"
    return cache.add(key, 1, timeout=settings.MAIL_COOLDOWN_SECONDS)


def _queue_mail(task, user_id: int | None) -> None:
    # A broken queue is logged, not shown: the user can ask for the mail again.
    transaction.on_commit(partial(task.delay, user_id), robust=True)


def _check_password_rules(raw: str, user: User, field: str) -> None:
    try:
        validate_password(raw, user)
    except DjangoValidationError as error:
        raise ValidationError({field: error.messages}) from error


@transaction.atomic
def issue_token(user: User, purpose: str) -> str:
    """Return a new single-use token. Earlier ones of the same purpose stop working."""
    lifetime = {
        Purpose.ACTIVATION: settings.ACTIVATION_TOKEN_LIFETIME,
        Purpose.PASSWORD_RESET: settings.PASSWORD_RESET_TOKEN_LIFETIME,
    }[purpose]
    raw = secrets.token_urlsafe(32)
    user.one_time_tokens.filter(purpose=purpose).delete()
    OneTimeToken.objects.create(
        user=user, purpose=purpose, digest=_digest(raw), expires_at=timezone.now() + lifetime
    )
    return raw


def _consume_token(raw: str, purpose: str) -> User:
    """Mark the token as used and return its owner, locked. Must run inside a transaction."""
    now = timezone.now()
    valid = OneTimeToken.objects.filter(digest=_digest(raw), purpose=purpose)
    # The conditional update lets only one of two concurrent requests through.
    if not valid.filter(used_at__isnull=True, expires_at__gt=now).update(used_at=now):
        raise ValidationError({"token": [BAD_LINK]})
    return User.objects.select_for_update().get(one_time_tokens__digest=_digest(raw))


@transaction.atomic
def register(*, email: str, name: str, raw_password: str) -> None:
    """Sign somebody up without telling whether the address already has an account.

    An existing account is never changed: its owner is told by mail instead. The same
    work (password rules, hashing, one query, one queued task) is done in every case.
    """
    email = User.objects.normalize_email(email)
    _check_password_rules(raw_password, User(email=email, name=name), "password")
    hashed = make_password(raw_password)
    user = User.objects.filter(email=email).first()
    created = False
    if user is None:
        try:
            with transaction.atomic():
                user = User.objects.create(email=email, name=name, password=hashed, is_active=False)
            created = True
        except IntegrityError:
            user = User.objects.get(email=email)  # somebody else was faster
    # A new account has no link that could be replaced, so it always gets its mail.
    if _mail_allowed("activation", email) or created:
        _queue_mail(tasks.send_registration_email, user.pk)


def _check_proof(user: User, raw_password: str | None, identity: Identity | None) -> None:
    """The mail link proves the mailbox; this proves the person also did the sign-up."""
    if identity is None:
        if not user.check_password(raw_password):
            raise ValidationError({"password": [WRONG_PROOF]})
    elif user.has_usable_password() or not (
        user.social_accounts.filter(provider=identity.provider, subject=identity.subject).exists()
    ):
        raise ValidationError({"facebook_token": ["This is not the account used at sign-up."]})


@transaction.atomic
def activate(
    raw_token: str, *, raw_password: str | None = None, identity: Identity | None = None
) -> User:
    user = _consume_token(raw_token, Purpose.ACTIVATION)
    if not user.is_pending:
        # Confirmed before, and possibly disabled since then.
        raise ValidationError({"token": [BAD_LINK]})
    _check_proof(user, raw_password, identity)  # a failure leaves the token unused
    user.is_active = True
    user.save(update_fields=["is_active", "updated_at"])
    return user


def resend_activation(email: str) -> None:
    pending = User.objects.pending().filter(email=User.objects.normalize_email(email))
    user_id = pending.values_list("pk", flat=True).first()
    if _mail_allowed("activation", email):
        # Queued even without a match, so that the answer takes the same time.
        _queue_mail(tasks.send_activation_email, user_id)


def request_password_reset(email: str) -> None:
    accounts = User.objects.can_reset_password().filter(email=User.objects.normalize_email(email))
    user_id = accounts.values_list("pk", flat=True).first()
    if _mail_allowed("password-reset", email):
        _queue_mail(tasks.send_password_reset_email, user_id)


def revoke_refresh_tokens(user: User) -> None:
    live = OutstandingToken.objects.filter(
        user=user, expires_at__gt=timezone.now(), blacklistedtoken__isnull=True
    )
    BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in live], ignore_conflicts=True
    )


def _replace_password(user: User, raw: str) -> None:
    _check_password_rules(raw, user, "new_password")
    user.set_password(raw)
    user.save(update_fields=["password", "updated_at"])
    user.one_time_tokens.filter(purpose=Purpose.PASSWORD_RESET).delete()
    revoke_refresh_tokens(user)


def _claim(user: User) -> None:
    """Give a pending account to whoever has now proven to own its address.

    Everything chosen by the person who signed up may belong to somebody else.
    """
    user.social_accounts.all().delete()
    user.one_time_tokens.all().delete()
    user.is_active = True
    user.save(update_fields=["is_active", "name", "password", "updated_at"])


@transaction.atomic
def reset_password(*, raw_token: str, raw_password: str) -> None:
    # A password that breaks the rules rolls back, and the token stays usable.
    user = _consume_token(raw_token, Purpose.PASSWORD_RESET)
    if not (user.is_active or user.is_pending):
        raise ValidationError({"token": [BAD_LINK]})
    pending = user.is_pending
    _replace_password(user, raw_password)
    if pending:
        user.name = user.email.partition("@")[0][:150]
        _claim(user)
    # Social links of an active account stay: they were only ever added after the owner
    # proved the address, so dropping them would lock out people who sign in that way.
    transaction.on_commit(partial(forget_failed_logins, user.email), robust=True)


@transaction.atomic
def change_password(*, user: User, current: str, new: str) -> None:
    user = User.objects.select_for_update().get(pk=user.pk)
    if not user.check_password(current):
        raise ValidationError({"current_password": ["The current password is not correct."]})
    _replace_password(user, new)


@transaction.atomic
def update_profile(user: User, changes: dict) -> User:
    user = User.objects.select_for_update().get(pk=user.pk)
    old_avatar = user.avatar.name if "avatar" in changes else ""
    for field in ("name", "avatar"):
        if field in changes:
            setattr(user, field, changes[field] or "")
    user.save(update_fields=[*changes, "updated_at"])
    if old_avatar and old_avatar != user.avatar.name:
        transaction.on_commit(partial(user.avatar.storage.delete, old_avatar), robust=True)
    return user


def _link(user: User, identity: Identity) -> None:
    try:
        with transaction.atomic():
            SocialAccount.objects.create(
                user=user, provider=identity.provider, subject=identity.subject
            )
    except IntegrityError as error:
        raise Conflict("This account is already linked to another profile.") from error


@transaction.atomic
def social_sign_in(identity: Identity) -> User:
    """Find or create the account of a verified provider identity.

    A new account whose e-mail address the provider does not vouch for is returned
    inactive: its owner has to confirm the address first. An existing account is linked
    only when the provider is the authority for the address and the account is an active,
    non-staff one. A pending account is taken over when the provider verified the address.
    """
    link = (
        SocialAccount.objects.select_related("user")
        .filter(provider=identity.provider, subject=identity.subject)
        .first()
    )
    if link:
        if not link.user.is_active:
            raise PermissionDenied("This account is not active.")
        update_last_login(None, link.user)
        return link.user

    email = User.objects.normalize_email(identity.email)
    if not email:
        raise ServiceError("The provider did not share an e-mail address.")

    user = User.objects.select_for_update().filter(email=email).first()
    if user:
        if identity.email_verified and user.is_pending:
            user.set_unusable_password()
            user.name = (identity.name or email.partition("@")[0])[:150]
            _claim(user)
        elif not (identity.authoritative and user.is_active and not user.is_staff):
            # Anything else could hand the account to somebody who does not own it.
            raise Conflict(f"{EMAIL_TAKEN} Sign in with your password, or reset it.")
        _link(user, identity)
    else:
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    email,
                    name=(identity.name or email.partition("@")[0])[:150],
                    is_active=identity.email_verified,
                )
        except IntegrityError as error:
            raise Conflict(EMAIL_TAKEN) from error
        _link(user, identity)
        if not user.is_active:
            _queue_mail(tasks.send_activation_email, user.pk)

    if user.is_active:
        update_last_login(None, user)
    return user


def purge_stale_data() -> dict[str, int]:
    """Delete expired tokens and accounts that were never confirmed."""
    now = timezone.now()
    cutoff = now - timedelta(days=settings.UNACTIVATED_ACCOUNT_DAYS)
    with transaction.atomic():
        jwt_count = OutstandingToken.objects.filter(expires_at__lt=now).delete()[0]
        link_count = OneTimeToken.objects.filter(
            Q(expires_at__lt=now) | Q(used_at__isnull=False)
        ).delete()[0]
        # An article protects its author from deletion; skip such a row instead of failing.
        stale = User.objects.never_activated(cutoff).exclude(articles__isnull=False)
        user_count = stale.delete()[1].get("users.User", 0)
    counts = {"refresh_tokens": jwt_count, "email_tokens": link_count, "users": user_count}
    logger.info("Purged stale data: %s", counts)
    return counts
