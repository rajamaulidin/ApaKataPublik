import uuid

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from billing.constants import QUOTA_CAPS
from billing.models import CreditLedger


class QuotaError(Exception):
    """Raised when a user has no eligible quota to start an analysis job."""


def _normalize_job_id(job_id: uuid.UUID | str) -> uuid.UUID:
    return job_id if isinstance(job_id, uuid.UUID) else uuid.UUID(str(job_id))


def get_available_quota_options(user) -> dict:
    """Return current quota state and run eligibility for a user (unlimited for staff/superuser)."""
    is_unlimited = bool(user.is_staff or user.is_superuser)
    has_subscription = bool(user.has_active_subscription)
    has_free_trial = not user.free_trial_used
    credit_balance = int(user.credit_balance)

    can_run = is_unlimited or has_subscription or has_free_trial or credit_balance >= 1

    return {
        "is_unlimited": is_unlimited,
        "has_subscription": has_subscription,
        "has_free_trial": has_free_trial,
        "credit_balance": credit_balance,
        "can_choose_free_or_credit": (
            (not is_unlimited) and (not has_subscription) and has_free_trial and credit_balance >= 1
        ),
        "can_run": can_run,
    }


def _select_non_subscription_source(user, preferred_source: str | None) -> str:
    has_free = not user.free_trial_used
    has_credit = user.credit_balance >= 1
    if not has_free and not has_credit:
        raise QuotaError("Kuota habis. Silakan beli paket kredit di halaman Langganan.")

    if preferred_source == "":
        preferred_source = None

    if preferred_source is None:
        return "FREE" if has_free else "CREDIT"

    if preferred_source not in ("FREE", "CREDIT"):
        raise QuotaError(f"Sumber kuota tidak valid: {preferred_source}")
    if preferred_source == "FREE" and not has_free:
        raise QuotaError("Percobaan gratis sudah digunakan.")
    if preferred_source == "CREDIT" and not has_credit:
        raise QuotaError("Saldo kredit tidak mencukupi.")
    return preferred_source


def reserve_quota_for_job(
    user_id: int,
    preferred_source: str | None = None,
    job_id: uuid.UUID | str | None = None,
) -> tuple[str, int]:
    """Atomically lock the user row and reserve quota (staff/superusers receive unlimited access)."""
    user_model = get_user_model()
    normalized_job_id = _normalize_job_id(job_id) if job_id is not None else None

    with transaction.atomic():
        user = user_model.objects.select_for_update().get(pk=user_id)

        if user.is_staff or user.is_superuser:
            return ("ADMIN", QUOTA_CAPS["ADMIN"])

        if user.has_active_subscription:
            return ("SUBSCRIPTION", QUOTA_CAPS["SUBSCRIPTION"])

        chosen = _select_non_subscription_source(user, preferred_source)
        if chosen == "FREE":
            user.free_trial_used = True
            user.save(update_fields=["free_trial_used"])
            return ("FREE", QUOTA_CAPS["FREE"])

        user.credit_balance -= 1
        user.save(update_fields=["credit_balance"])
        CreditLedger.objects.create(
            user=user,
            delta=-1,
            reason=CreditLedger.Reason.CONSUME,
            job_id=normalized_job_id,
        )
        return ("CREDIT", QUOTA_CAPS["CREDIT"])


def refund_quota_for_job(user_id: int, quota_source: str, job_id: uuid.UUID | str) -> bool:
    """Atomically and idempotently refund reserved quota for a failed job."""
    if quota_source not in QUOTA_CAPS:
        raise QuotaError(f"Sumber kuota tidak valid: {quota_source}")
    if job_id is None:
        raise ValueError("job_id is required for idempotent quota refund")
    if quota_source in ("ADMIN", "SUBSCRIPTION"):
        return False

    normalized_job_id = _normalize_job_id(job_id)
    user_model = get_user_model()

    with transaction.atomic():
        user = user_model.objects.select_for_update().get(pk=user_id)

        if CreditLedger.objects.filter(
            job_id=normalized_job_id,
            reason=CreditLedger.Reason.REFUND,
        ).exists():
            return False

        delta = 1 if quota_source == "CREDIT" else 0
        try:
            with transaction.atomic():
                CreditLedger.objects.create(
                    user=user,
                    delta=delta,
                    reason=CreditLedger.Reason.REFUND,
                    job_id=normalized_job_id,
                )
        except IntegrityError:
            return False

        if quota_source == "CREDIT":
            user.credit_balance += 1
            user.save(update_fields=["credit_balance"])
        elif quota_source == "FREE":
            user.free_trial_used = False
            user.save(update_fields=["free_trial_used"])

        return True
