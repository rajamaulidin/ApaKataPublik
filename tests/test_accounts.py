import os
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.utils import timezone


@pytest.mark.django_db
def test_user_defaults_for_new_account():
    user_model = get_user_model()
    user = user_model.objects.create_user(username="mhs1", email="mhs1@example.com")

    assert user_model._meta.label == "accounts.User"
    assert user.google_id is None
    assert user.free_trial_used is False
    assert user.credit_balance == 0
    assert user.subscription_plan is None
    assert user.subscription_expires_at is None
    assert user.has_active_subscription is False


@pytest.mark.django_db
def test_user_has_active_subscription_checks_expiry():
    user_model = get_user_model()
    now = timezone.now()

    active_user = user_model.objects.create_user(
        username="sub_active",
        email="active@example.com",
        subscription_plan="MONTHLY",
        subscription_expires_at=now + timedelta(days=7),
    )
    expired_user = user_model.objects.create_user(
        username="sub_expired",
        email="expired@example.com",
        subscription_plan="WEEKLY",
        subscription_expires_at=now - timedelta(minutes=1),
    )

    assert active_user.has_active_subscription is True
    assert expired_user.has_active_subscription is False


@pytest.mark.django_db
def test_standard_email_signup_is_closed(client):
    from accounts.adapters import GoogleOnlyAccountAdapter

    adapter = GoogleOnlyAccountAdapter()
    request = RequestFactory().get("/accounts/signup/")
    assert adapter.is_open_for_signup(request) is False

    response = client.get("/accounts/signup/")
    assert response.status_code == 200
    content = response.content.decode("utf-8")
    assert "Masuk dengan Google" in content
    assert 'name="password1"' not in content
    assert 'type="password"' not in content


@pytest.mark.django_db
def test_google_social_adapter_allows_signup_and_sets_google_id(client):
    from allauth.account.models import EmailAddress
    from allauth.socialaccount.models import SocialAccount, SocialLogin

    from accounts.adapters import GoogleSocialAccountAdapter

    user_model = get_user_model()
    adapter = GoogleSocialAccountAdapter()
    request = RequestFactory().get("/accounts/google/login/callback/")
    request.session = client.session

    google_account = SocialAccount(provider="google", uid="google-uid-987654321")
    user = user_model(
        email="mahasiswa@kampus.ac.id",
        first_name="Siti",
        last_name="Rahma",
    )
    sociallogin = SocialLogin(
        user=user,
        account=google_account,
        email_addresses=[
            EmailAddress(email="mahasiswa@kampus.ac.id", verified=True, primary=True)
        ],
    )

    assert adapter.is_open_for_signup(request, sociallogin) is True
    saved_user = adapter.save_user(request, sociallogin)

    saved_user.refresh_from_db()
    assert saved_user.google_id == "google-uid-987654321"
    assert saved_user.has_usable_password() is False

    other_account = SocialAccount(provider="github", uid="gh-123")
    other_login = SocialLogin(user=user_model(email="x@example.com"), account=other_account)
    assert adapter.is_open_for_signup(request, other_login) is False

    blank_account = SocialAccount(provider="", uid="blank-123")
    blank_login = SocialLogin(user=user_model(email="blank@example.com"), account=blank_account)
    assert adapter.is_open_for_signup(request, blank_login) is False

    saved_blank = adapter.save_user(request, blank_login)
    saved_blank.refresh_from_db()
    assert saved_blank.google_id is None


@pytest.mark.django_db
def test_standard_email_signup_post_does_not_create_user(client):
    user_model = get_user_model()
    initial_count = user_model.objects.count()

    response = client.post(
        "/accounts/signup/",
        {
            "username": "intruder",
            "email": "intruder@example.com",
            "password1": "Str0ngPass!123",
            "password2": "Str0ngPass!123",
        },
    )

    assert response.status_code == 200
    assert user_model.objects.count() == initial_count
    assert "Masuk dengan Google" in response.content.decode("utf-8")


@pytest.mark.django_db
def test_google_login_post_redirects_to_google_oauth(client):
    response = client.post("/accounts/google/login/")
    assert response.status_code == 302
    assert response["Location"].startswith("https://accounts.google.com/o/oauth2/v2/auth")


@pytest.mark.django_db
def test_password_login_blocked_on_allauth_but_allowed_on_admin(client):
    user_model = get_user_model()
    user_model.objects.create_superuser(
        username="adminuser",
        email="admin@example.com",
        password="AdminSecretPassword123!",
    )

    allauth_resp = client.post(
        "/accounts/login/",
        {"login": "adminuser", "password": "AdminSecretPassword123!"},
    )
    assert allauth_resp.status_code == 200
    assert "_auth_user_id" not in client.session

    admin_resp = client.post(
        "/admin/login/",
        {"username": "adminuser", "password": "AdminSecretPassword123!", "next": "/admin/"},
    )
    assert admin_resp.status_code == 302
    assert "_auth_user_id" in client.session


@pytest.mark.django_db
def test_password_management_routes_are_disabled(client):
    user_model = get_user_model()
    user = user_model.objects.create_user(username="mhs_pw", email="mhs_pw@example.com")

    for path in (
        "/accounts/password/reset/",
        "/accounts/password/set/",
        "/accounts/password/change/",
    ):
        assert client.get(path).status_code in (403, 404)
        assert client.post(path, {"email": "mhs_pw@example.com"}).status_code in (403, 404)

    client.force_login(user)
    for path in (
        "/accounts/password/reset/",
        "/accounts/password/set/",
        "/accounts/password/change/",
    ):
        assert client.get(path).status_code in (403, 404)
        assert client.post(path, {"password1": "NewPass!123", "password2": "NewPass!123"}).status_code in (403, 404)


@pytest.mark.django_db
def test_send_password_reset_mail_is_noop(monkeypatch):
    from accounts.adapters import GoogleOnlyAccountAdapter

    user_model = get_user_model()
    user = user_model.objects.create_user(username="mhs_mail", email="mhs_mail@example.com")
    adapter = GoogleOnlyAccountAdapter()

    def _forbid_send_mail(*args, **kwargs):
        raise AssertionError("send_mail must not be called")

    monkeypatch.setattr(adapter, "send_mail", _forbid_send_mail)
    assert adapter.send_password_reset_mail(user, user.email, {}) is None


@pytest.mark.django_db
def test_login_page_renders_google_only_cta(client):
    response = client.get("/accounts/login/?next=/history/")
    assert response.status_code == 200

    content = response.content.decode("utf-8")
    assert "ApaKataPublik" in content
    assert "Masuk dengan Google" in content
    assert "1x Percobaan Gratis langsung aktif setelah masuk (maks 500 komentar)" in content
    assert "/accounts/google/login/?next=%2Fhistory%2F" in content
    assert 'type="password"' not in content
    assert 'name="password1"' not in content
    assert 'name="login"' not in content


def test_allauth_and_auth_settings_configured():
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert "allauth.account.middleware.AccountMiddleware" in settings.MIDDLEWARE
    assert settings.ACCOUNT_ADAPTER == "accounts.adapters.GoogleOnlyAccountAdapter"
    assert settings.SOCIALACCOUNT_ADAPTER == "accounts.adapters.GoogleSocialAccountAdapter"
    assert settings.ACCOUNT_EMAIL_VERIFICATION == "none"
    assert settings.SOCIALACCOUNT_AUTO_SIGNUP is True
    assert settings.SOCIALACCOUNT_LOGIN_ON_GET is False
    assert settings.LOGIN_REDIRECT_URL == "/"
    assert settings.LOGOUT_REDIRECT_URL == "/accounts/login/"
    assert "google" in settings.SOCIALACCOUNT_PROVIDERS
    app_cfg = settings.SOCIALACCOUNT_PROVIDERS["google"]["APP"]
    assert app_cfg["client_id"] == os.environ.get("GOOGLE_CLIENT_ID", "")
    assert app_cfg["secret"] == os.environ.get("GOOGLE_CLIENT_SECRET", "")
