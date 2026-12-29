"""Background work. Tasks receive ids and check the current state, so a second run is harmless."""

from urllib.parse import urlencode

from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from users.models import OneTimeToken, User

# SMTP errors are subclasses of OSError.
MAIL_TASK = {"autoretry_for": (OSError,), "retry_backoff": True, "max_retries": 5}


def _link(url: str, token: str) -> dict:
    return {"token": token, "link": f"{url}?{urlencode({'token': token})}"}


def _send(user: User, template: str, subject: str, context: dict | None = None) -> None:
    context = {"user": user, **(context or {})}
    message = EmailMultiAlternatives(
        subject, render_to_string(f"users/email/{template}.txt", context), to=[user.email]
    )
    message.attach_alternative(
        render_to_string(f"users/email/{template}.html", context), "text/html"
    )
    message.send()


def _send_activation(user: User) -> None:
    from users import services  # services imports this module

    # The token is created here, so that it never travels through the queue.
    token = services.issue_token(user, OneTimeToken.Purpose.ACTIVATION)
    context = _link(settings.ACTIVATION_URL, token) | {"social": not user.has_usable_password()}
    _send(user, "activation", "Activate your account", context)


@shared_task(**MAIL_TASK)
def send_activation_email(user_id: int | None) -> None:
    if user := User.objects.pending().filter(pk=user_id).first():
        _send_activation(user)


@shared_task(**MAIL_TASK)
def send_registration_email(user_id: int) -> None:
    """Answer a sign-up: activate a pending account, or point to the existing one."""
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        return
    if user.is_pending:
        _send_activation(user)
    elif user.is_active:
        _send(user, "already_registered", "You already have an account")


@shared_task(**MAIL_TASK)
def send_password_reset_email(user_id: int | None) -> None:
    from users import services

    user = User.objects.can_reset_password().filter(pk=user_id).first()
    if user is None:
        return
    token = services.issue_token(user, OneTimeToken.Purpose.PASSWORD_RESET)
    _send(user, "password_reset", "Reset your password", _link(settings.PASSWORD_RESET_URL, token))


@shared_task
def purge_stale_data() -> None:
    from users import services

    services.purge_stale_data()
