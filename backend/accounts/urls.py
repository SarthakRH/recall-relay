from django.urls import path

from accounts import views

urlpatterns = [
    path("auth/csrf", views.CsrfTokenView.as_view(), name="auth-csrf"),
    path("auth/login", views.LoginView.as_view(), name="auth-login"),
    path("auth/mfa/setup", views.MfaSetupStartView.as_view(), name="mfa-setup-start"),
    path("auth/mfa/setup/confirm", views.MfaSetupConfirmView.as_view(), name="mfa-setup-confirm"),
    path("auth/mfa/verify", views.MfaVerifyView.as_view(), name="mfa-verify"),
    path("auth/password-reset", views.PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path(
        "auth/password-reset/confirm",
        views.PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path("auth/logout", views.LogoutView.as_view(), name="auth-logout"),
    path("auth/me", views.MeView.as_view(), name="auth-me"),
    path("auth/select-tenant", views.SelectTenantView.as_view(), name="auth-select-tenant"),
    path("tenant", views.CurrentTenantView.as_view(), name="tenant-current"),
    path("members", views.MemberListView.as_view(), name="member-list"),
    path("members/<str:membership_id>", views.MemberDetailView.as_view(), name="member-detail"),
    path("invitations", views.InvitationView.as_view(), name="invitation-create"),
    path("invitations/accept", views.InvitationAcceptView.as_view(), name="invitation-accept"),
]
