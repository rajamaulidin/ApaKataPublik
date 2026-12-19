import hashlib

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


def normalize_email_for_trial_hash(email: str) -> str:
    """Canonicalize email (including Gmail dot/plus-alias rules) before one-way hashing."""
    cleaned = (email or "").strip().lower()
    if "@" not in cleaned:
        return cleaned
    local, domain = cleaned.rsplit("@", 1)
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def hash_trial_identity(kind: str, value: str) -> str:
    """Return a non-reversible SHA-256 hex digest for trial-abuse prevention without storing PII."""
    normalized = normalize_email_for_trial_hash(value) if kind == "email" else (value or "").strip().lower()
    return hashlib.sha256(f"akp-trial:{kind}:{normalized}".encode("utf-8")).hexdigest()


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


class DeletedTrialHash(models.Model):
    """One-way hashes of deleted accounts that already consumed their free trial (zero PII)."""

    identity_hash = models.CharField(max_length=64, unique=True)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Deleted Trial Hash"
        verbose_name_plural = "Deleted Trial Hashes"

    def __str__(self) -> str:
        return self.identity_hash[:12]


def record_deleted_trial_user(user: User) -> None:
    """Persist one-way hashes when a user who already used free trial deletes their account."""
    if not user.free_trial_used:
        return
    hashes = []
    if user.email:
        hashes.append(hash_trial_identity("email", user.email))
    if user.google_id:
        hashes.append(hash_trial_identity("google", user.google_id))
    for digest in set(hashes):
        DeletedTrialHash.objects.get_or_create(identity_hash=digest)


def has_prior_deleted_trial(email: str = "", google_id: str = "") -> bool:
    """Check whether a newly signing-up Google account previously consumed and deleted a free trial."""
    candidates = []
    if email:
        candidates.append(hash_trial_identity("email", email))
    if google_id:
        candidates.append(hash_trial_identity("google", google_id))
    if not candidates:
        return False
    return DeletedTrialHash.objects.filter(identity_hash__in=candidates).exists()
