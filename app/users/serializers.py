from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import get_md5_hash_password

from users.models import User
from users.validators import AVATAR_VALIDATORS

# Longer input only costs hashing time.
MAX_PASSWORD_LENGTH = 128


def password_field(**kwargs) -> serializers.CharField:
    return serializers.CharField(
        write_only=True,
        max_length=MAX_PASSWORD_LENGTH,
        trim_whitespace=False,
        style={"input_type": "password"},
        **kwargs,
    )


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    name = serializers.CharField(max_length=150)
    password = password_field()


class ActivateSerializer(serializers.Serializer):
    """The token from the mail, plus what was used to sign up."""

    token = serializers.CharField(max_length=200)
    password = password_field(required=False)
    facebook_token = serializers.CharField(max_length=1024, required=False, write_only=True)

    def validate(self, attrs):
        if ("password" in attrs) == ("facebook_token" in attrs):
            raise serializers.ValidationError("Send either password or facebook_token.")
        return attrs


class EmailSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)


class PasswordResetSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=200)
    new_password = password_field()


class PasswordChangeSerializer(serializers.Serializer):
    current_password = password_field()
    new_password = password_field()


class GoogleSignInSerializer(serializers.Serializer):
    id_token = serializers.CharField(max_length=4096)


class FacebookSignInSerializer(serializers.Serializer):
    access_token = serializers.CharField(max_length=1024)


class TokenPairSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


class UserSerializer(serializers.ModelSerializer):
    avatar = serializers.ImageField(required=False, allow_null=True, validators=AVATAR_VALIDATORS)

    class Meta:
        model = User
        fields = ["id", "email", "name", "avatar"]
        read_only_fields = ["id", "email"]


class LoginSerializer(TokenObtainPairSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"] = password_field()


class RefreshSerializer(TokenRefreshSerializer):
    """Also refuses tokens of deleted users and of users who changed their password."""

    def validate(self, attrs):
        payload = RefreshToken(attrs["refresh"]).payload
        # The lock makes two requests with the same token run one after the other.
        user = (
            User.objects.select_for_update()
            .filter(pk=payload.get(api_settings.USER_ID_CLAIM))
            .first()
        )
        stale = user is None or payload.get(
            api_settings.REVOKE_TOKEN_CLAIM
        ) != get_md5_hash_password(user.password)
        if stale:
            raise AuthenticationFailed(
                self.error_messages["no_active_account"], "no_active_account"
            )
        return super().validate(attrs)
