from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, status
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenBlacklistView, TokenObtainPairView, TokenRefreshView

from users import services, social
from users.serializers import (
    ActivateSerializer,
    DetailSerializer,
    EmailSerializer,
    FacebookSignInSerializer,
    GoogleSignInSerializer,
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetSerializer,
    RefreshSerializer,
    RegisterSerializer,
    TokenPairSerializer,
    UserSerializer,
)
from users.throttling import AuthThrottle, FailedLoginThrottle

MAIL_SENT = "If the address matches an account, a message is on its way."
CONFIRM_EMAIL = "Check your mailbox to finish signing up."


def detail(message: str, code: int = status.HTTP_200_OK) -> Response:
    return Response({"detail": message}, status=code)


def token_pair(user) -> Response:
    refresh = RefreshToken.for_user(user)
    return Response({"access": str(refresh.access_token), "refresh": str(refresh)})


class ThrottledMixin:
    throttle_classes = [AuthThrottle]
    throttle_scope = "auth"


class PublicView(ThrottledMixin, generics.GenericAPIView):
    """No authentication: a stale Authorization header must not block signing in."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get_authenticate_header(self, request) -> str:
        return 'Bearer realm="api"'

    def validated(self, request) -> dict:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class RegisterView(PublicView):
    serializer_class = RegisterSerializer

    @extend_schema(responses={201: DetailSerializer})
    def post(self, request):
        data = self.validated(request)
        services.register(email=data["email"], name=data["name"], raw_password=data["password"])
        return detail(CONFIRM_EMAIL, status.HTTP_201_CREATED)


class ActivateView(PublicView):
    serializer_class = ActivateSerializer

    @extend_schema(responses=DetailSerializer)
    def post(self, request):
        data = self.validated(request)
        identity = None
        if "facebook_token" in data:
            try:
                identity = social.verify_facebook(data["facebook_token"])
            except AuthenticationFailed as error:
                raise ValidationError({"facebook_token": [str(error.detail)]}) from error
        services.activate(data["token"], raw_password=data.get("password"), identity=identity)
        return detail("The account is active. You can sign in.")


class ResendActivationView(PublicView):
    serializer_class = EmailSerializer

    @extend_schema(responses=DetailSerializer)
    def post(self, request):
        services.resend_activation(self.validated(request)["email"])
        return detail(MAIL_SENT)


class ForgotPasswordView(PublicView):
    serializer_class = EmailSerializer

    @extend_schema(responses=DetailSerializer)
    def post(self, request):
        services.request_password_reset(self.validated(request)["email"])
        return detail(MAIL_SENT)


class ResetPasswordView(PublicView):
    serializer_class = PasswordResetSerializer

    @extend_schema(responses=DetailSerializer)
    def post(self, request):
        data = self.validated(request)
        services.reset_password(raw_token=data["token"], raw_password=data["new_password"])
        return detail("The password was changed. You can sign in.")


class ChangePasswordView(ThrottledMixin, generics.GenericAPIView):
    serializer_class = PasswordChangeSerializer
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={204: OpenApiResponse(description="Changed. Sign in again.")})
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.change_password(
            user=request.user, current=data["current_password"], new=data["new_password"]
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class LoginView(ThrottledMixin, TokenObtainPairView):
    serializer_class = LoginSerializer
    _serializer_class = ""

    def post(self, request, *args, **kwargs):
        # Checked here, after the per-client limit: a blocked client must not be able
        # to keep filling the counter of an address.
        failures = FailedLoginThrottle()
        if not failures.allow_request(request, self):
            self.throttled(request, failures.wait())
        response = super().post(request, *args, **kwargs)
        failures.refund()
        return response


class RefreshView(ThrottledMixin, TokenRefreshView):
    serializer_class = RefreshSerializer
    _serializer_class = ""

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        return super().post(request, *args, **kwargs)


class LogoutView(ThrottledMixin, TokenBlacklistView):
    pass


class GoogleSignInView(PublicView):
    serializer_class = GoogleSignInSerializer
    verify = staticmethod(social.verify_google)
    field = "id_token"

    @extend_schema(responses={200: TokenPairSerializer, 202: DetailSerializer})
    def post(self, request):
        # The provider is called before the database transaction starts.
        identity = self.verify(self.validated(request)[self.field])
        user = services.social_sign_in(identity)
        if not user.is_active:
            return detail(CONFIRM_EMAIL, status.HTTP_202_ACCEPTED)
        return token_pair(user)


class FacebookSignInView(GoogleSignInView):
    serializer_class = FacebookSignInSerializer
    verify = staticmethod(social.verify_facebook)
    field = "access_token"


@extend_schema_view(patch=extend_schema(summary="Change the name or the avatar"))
class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return self.request.user

    def perform_update(self, serializer) -> None:
        serializer.instance = services.update_profile(self.request.user, serializer.validated_data)
