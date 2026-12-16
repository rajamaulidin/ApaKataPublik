from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter


class GoogleOnlyAccountAdapter(DefaultAccountAdapter):
    """Disable standard email/password registration, login, and reset emails for end users."""

    def is_open_for_signup(self, request) -> bool:
        return False

    def authenticate(self, request, **credentials):
        return None

    def send_password_reset_mail(self, user, email, context) -> None:
        return None


class GoogleSocialAccountAdapter(DefaultSocialAccountAdapter):
    """Permit Google OAuth signup and persist the Google UID on the user record."""

    def is_open_for_signup(self, request, sociallogin) -> bool:
        return sociallogin.account.provider == "google"

    def save_user(self, request, sociallogin, form=None):
        user = sociallogin.user
        if sociallogin.account.provider == "google" and sociallogin.account.uid:
            user.google_id = sociallogin.account.uid
        return super().save_user(request, sociallogin, form=form)
