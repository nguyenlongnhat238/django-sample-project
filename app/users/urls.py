from django.urls import path

from users import views

auth_urlpatterns = [
    path("register", views.RegisterView.as_view(), name="register"),
    path("activate", views.ActivateView.as_view(), name="activate"),
    path("resend-activation", views.ResendActivationView.as_view(), name="resend-activation"),
    path("login", views.LoginView.as_view(), name="login"),
    path("refresh", views.RefreshView.as_view(), name="refresh"),
    path("logout", views.LogoutView.as_view(), name="logout"),
    path("password/forgot", views.ForgotPasswordView.as_view(), name="password-forgot"),
    path("password/reset", views.ResetPasswordView.as_view(), name="password-reset"),
    path("password/change", views.ChangePasswordView.as_view(), name="password-change"),
    path("social/google", views.GoogleSignInView.as_view(), name="google"),
    path("social/facebook", views.FacebookSignInView.as_view(), name="facebook"),
]

user_urlpatterns = [
    path("me", views.MeView.as_view(), name="me"),
]
