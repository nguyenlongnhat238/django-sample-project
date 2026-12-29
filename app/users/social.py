"""Check what a client received from Google or Facebook, on the server side."""

import hashlib
import hmac
from dataclasses import dataclass
from functools import cache

import jwt
import requests
from django.conf import settings
from rest_framework.exceptions import AuthenticationFailed

from core.exceptions import ServiceUnavailable
from users.models import SocialAccount

GOOGLE_KEYS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
FACEBOOK_GRAPH_URL = "https://graph.facebook.com"
TIMEOUT = 5


@dataclass(frozen=True)
class Identity:
    provider: str
    subject: str
    email: str
    email_verified: bool
    name: str
    # The provider runs the mailbox, so it knows who owns the address today.
    authoritative: bool = False


@cache
def _google_keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(GOOGLE_KEYS_URL, timeout=TIMEOUT)


def verify_google(id_token: str) -> Identity:
    if not settings.GOOGLE_CLIENT_ID:
        raise ServiceUnavailable("Google sign-in is not configured.")
    try:
        key = _google_keys().get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=settings.GOOGLE_CLIENT_ID,
            issuer=GOOGLE_ISSUERS,
            options={"require": ["aud", "exp", "iat", "iss", "sub"]},
            leeway=10,
        )
    except jwt.PyJWKClientConnectionError as error:
        raise ServiceUnavailable("Google cannot be reached.") from error
    except jwt.PyJWTError as error:
        raise AuthenticationFailed("The Google token is not valid.") from error
    if claims.get("email_verified") not in (True, "true"):
        raise AuthenticationFailed("The Google account has no verified e-mail address.")
    email = claims.get("email", "")
    return Identity(
        provider=SocialAccount.Provider.GOOGLE,
        subject=str(claims["sub"]),
        email=email,
        email_verified=True,
        name=claims.get("name", ""),
        # Gmail, or a Google Workspace domain. Other addresses were checked only once.
        authoritative=email.lower().endswith("@gmail.com") or bool(claims.get("hd")),
    )


def _graph(path: str, params: dict) -> dict:
    try:
        response = requests.get(f"{FACEBOOK_GRAPH_URL}/{path}", params=params, timeout=TIMEOUT)
        if response.status_code >= 500:
            raise ServiceUnavailable("Facebook cannot be reached.")
        return response.json()
    except requests.RequestException, ValueError:
        # The error text holds the full URL with credentials: do not chain or log it.
        raise ServiceUnavailable("Facebook cannot be reached.") from None


def verify_facebook(given: str) -> Identity:
    app_id = settings.FACEBOOK_APP_ID
    app_key = settings.FACEBOOK_APP_SECRET
    if not (app_id and app_key):
        raise ServiceUnavailable("Facebook sign-in is not configured.")
    invalid = AuthenticationFailed("The Facebook token is not valid.")

    info = _graph("debug_token", {"input_token": given, "access_token": f"{app_id}|{app_key}"}).get(
        "data", {}
    )
    # A token issued to another application must not open an account here.
    if not (info.get("is_valid") and str(info.get("app_id")) == app_id and info.get("user_id")):
        raise invalid

    proof = hmac.new(app_key.encode(), given.encode(), hashlib.sha256).hexdigest()
    profile = _graph(
        "me", {"fields": "id,name,email", "access_token": given, "appsecret_proof": proof}
    )
    if profile.get("id") != info["user_id"]:
        raise invalid
    return Identity(
        provider=SocialAccount.Provider.FACEBOOK,
        subject=profile["id"],
        email=profile.get("email", ""),
        # Facebook gives no statement about whether the address was confirmed.
        email_verified=False,
        name=profile.get("name", ""),
    )
