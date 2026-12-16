from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class User(AbstractUser):
    """Custom user model storing Google OAuth identity, trial status, credits, and subscription."""

    google_id = models.CharField(max_length=255, unique=True, null=True, blank=True)
    free_trial_used = models.BooleanField(default=False)
    credit_balance = models.PositiveIntegerField(default=0)
    subscription_plan = models.CharField(max_length=20, null=True, blank=True)
    subscription_expires_at = models.DateTimeField(null=True, blank=True)

    @property
    def has_active_subscription(self) -> bool:
        """Return True when the user has an unexpired subscription."""
        return (
            self.subscription_expires_at is not None
            and self.subscription_expires_at > timezone.now()
        )
