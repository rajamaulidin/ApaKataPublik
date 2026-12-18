import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models.query import QuerySet
from django.utils import timezone


@pytest.mark.django_db
def test_billing_constants_match_spec():
    from billing.constants import PACKAGES, QUOTA_CAPS, STOREFRONT_PACKAGE_CODES, SUBSCRIPTION_DAILY_LIMIT

    assert QUOTA_CAPS == {"FREE": 500, "CREDIT": 5000, "SUBSCRIPTION": 5000}
    assert SUBSCRIPTION_DAILY_LIMIT == 5
    assert STOREFRONT_PACKAGE_CODES == ("CREDIT_1", "RISET_5", "PRO_20")
    assert {"CREDIT_1", "RISET_5", "PRO_20", "WEEKLY", "MONTHLY"}.issubset(set(PACKAGES.keys()))

    assert PACKAGES["CREDIT_1"]["code"] == "CREDIT_1"
    assert PACKAGES["CREDIT_1"]["amount_idr"] == 5000
    assert PACKAGES["CREDIT_1"]["credits"] == 1
    assert PACKAGES["CREDIT_1"]["duration_days"] == 0
    assert PACKAGES["CREDIT_1"]["max_comments"] == 5000
    assert PACKAGES["CREDIT_1"]["daily_limit"] is None

    assert PACKAGES["RISET_5"]["code"] == "RISET_5"
    assert PACKAGES["RISET_5"]["amount_idr"] == 20000
    assert PACKAGES["RISET_5"]["credits"] == 5
    assert PACKAGES["RISET_5"]["duration_days"] == 0
    assert PACKAGES["RISET_5"]["max_comments"] == 5000
    assert PACKAGES["RISET_5"]["daily_limit"] is None

    assert PACKAGES["PRO_20"]["code"] == "PRO_20"
    assert PACKAGES["PRO_20"]["amount_idr"] == 60000
    assert PACKAGES["PRO_20"]["credits"] == 20
    assert PACKAGES["PRO_20"]["duration_days"] == 0
    assert PACKAGES["PRO_20"]["max_comments"] == 5000
    assert PACKAGES["PRO_20"]["daily_limit"] is None


@pytest.mark.django_db
def test_reserve_free_trial_only_sets_free_trial_used():
    from billing.models import CreditLedger
    from billing.quota import get_available_quota_options, reserve_quota_for_job

    user = get_user_model().objects.create_user(username="free_only", email="free@example.com")

    options_before = get_available_quota_options(user)
    assert options_before == {
        "has_subscription": False,
        "subscription_daily_used": 0,
        "subscription_daily_limit": 5,
        "has_free_trial": True,
        "credit_balance": 0,
        "can_choose_free_or_credit": False,
        "can_run": True,
    }

    quota_source, max_comments = reserve_quota_for_job(user.id)
    assert (quota_source, max_comments) == ("FREE", 500)

    user.refresh_from_db()
    assert user.free_trial_used is True
    assert user.credit_balance == 0
    assert CreditLedger.objects.filter(user=user).count() == 0

    options_after = get_available_quota_options(user)
    assert options_after["has_free_trial"] is False
    assert options_after["can_run"] is False


@pytest.mark.django_db
def test_reserve_with_both_free_and_credit_respects_preferred_source():
    from billing.models import CreditLedger
    from billing.quota import get_available_quota_options, reserve_quota_for_job

    user_model = get_user_model()
    user_credit = user_model.objects.create_user(
        username="both_credit",
        email="both_credit@example.com",
        free_trial_used=False,
        credit_balance=1,
    )
    assert get_available_quota_options(user_credit)["can_choose_free_or_credit"] is True

    job_id = uuid.uuid4()
    source, cap = reserve_quota_for_job(user_credit.id, preferred_source="CREDIT", job_id=job_id)
    assert (source, cap) == ("CREDIT", 5000)

    user_credit.refresh_from_db()
    assert user_credit.free_trial_used is False
    assert user_credit.credit_balance == 0
    ledger = CreditLedger.objects.get(user=user_credit, job_id=job_id)
    assert ledger.delta == -1
    assert ledger.reason == "CONSUME"

    user_free = user_model.objects.create_user(
        username="both_free",
        email="both_free@example.com",
        free_trial_used=False,
        credit_balance=2,
    )
    source_free, cap_free = reserve_quota_for_job(user_free.id, preferred_source="FREE")
    assert (source_free, cap_free) == ("FREE", 500)
    user_free.refresh_from_db()
    assert user_free.free_trial_used is True
    assert user_free.credit_balance == 2

    user_default = user_model.objects.create_user(
        username="both_default",
        email="both_default@example.com",
        free_trial_used=False,
        credit_balance=2,
    )
    source_default, cap_default = reserve_quota_for_job(user_default.id)
    assert (source_default, cap_default) == ("FREE", 500)
    user_default.refresh_from_db()
    assert user_default.free_trial_used is True
    assert user_default.credit_balance == 2


@pytest.mark.django_db
def test_reserve_single_source_auto_and_unavailable_preferred_raises():
    from billing.quota import QuotaError, reserve_quota_for_job

    user_model = get_user_model()

    credit_only = user_model.objects.create_user(
        username="credit_only",
        email="credit_only@example.com",
        free_trial_used=True,
        credit_balance=1,
    )
    with pytest.raises(QuotaError):
        reserve_quota_for_job(credit_only.id, preferred_source="FREE")
    credit_only.refresh_from_db()
    assert credit_only.credit_balance == 1

    assert reserve_quota_for_job(credit_only.id) == ("CREDIT", 5000)
    credit_only.refresh_from_db()
    assert credit_only.credit_balance == 0

    free_only = user_model.objects.create_user(
        username="free_only2",
        email="free_only2@example.com",
        free_trial_used=False,
        credit_balance=0,
    )
    with pytest.raises(QuotaError):
        reserve_quota_for_job(free_only.id, preferred_source="CREDIT")
    with pytest.raises(QuotaError):
        reserve_quota_for_job(free_only.id, preferred_source="INVALID")
    free_only.refresh_from_db()
    assert free_only.free_trial_used is False


@pytest.mark.django_db
def test_active_subscription_prioritized_and_enforces_daily_limit(monkeypatch):
    from billing import quota
    from billing.quota import QuotaError, get_available_quota_options, reserve_quota_for_job

    user = get_user_model().objects.create_user(
        username="sub_user",
        email="sub@example.com",
        free_trial_used=False,
        credit_balance=3,
        subscription_plan="MONTHLY",
        subscription_expires_at=timezone.now() + timedelta(days=10),
    )

    assert quota.get_today_subscription_job_count(user) == 0

    monkeypatch.setattr(quota, "get_today_subscription_job_count", lambda u: 4)
    opts = get_available_quota_options(user)
    assert opts["has_subscription"] is True
    assert opts["subscription_daily_used"] == 4
    assert opts["subscription_daily_limit"] == 5
    assert opts["can_choose_free_or_credit"] is False
    assert opts["can_run"] is True

    assert reserve_quota_for_job(user.id, preferred_source="CREDIT") == ("SUBSCRIPTION", 5000)
    user.refresh_from_db()
    assert user.free_trial_used is False
    assert user.credit_balance == 3

    monkeypatch.setattr(quota, "get_today_subscription_job_count", lambda u: 5)
    opts_full = get_available_quota_options(user)
    assert opts_full["subscription_daily_used"] == 5
    assert opts_full["can_run"] is False

    with pytest.raises(QuotaError):
        reserve_quota_for_job(user.id)


@pytest.mark.django_db
def test_expired_subscription_and_empty_quota_behavior():
    from billing.quota import QuotaError, get_available_quota_options, reserve_quota_for_job

    user = get_user_model().objects.create_user(
        username="no_quota",
        email="noquota@example.com",
        free_trial_used=True,
        credit_balance=0,
        subscription_plan="WEEKLY",
        subscription_expires_at=timezone.now() - timedelta(hours=1),
    )

    opts = get_available_quota_options(user)
    assert opts["has_subscription"] is False
    assert opts["can_run"] is False

    with pytest.raises(QuotaError):
        reserve_quota_for_job(user.id)


@pytest.mark.django_db
def test_double_submit_one_credit_and_uses_select_for_update_in_atomic(monkeypatch):
    from billing.models import CreditLedger
    from billing.quota import QuotaError, reserve_quota_for_job

    user_model = get_user_model()
    user = user_model.objects.create_user(
        username="race_user",
        email="race@example.com",
        free_trial_used=True,
        credit_balance=1,
    )

    observed_locks = []
    orig_select_for_update = QuerySet.select_for_update

    def spy_select_for_update(self, *args, **kwargs):
        if self.model is user_model:
            observed_locks.append(connection.in_atomic_block)
        return orig_select_for_update(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy_select_for_update)

    assert reserve_quota_for_job(user.id, job_id=uuid.uuid4()) == ("CREDIT", 5000)
    with pytest.raises(QuotaError):
        reserve_quota_for_job(user.id, job_id=uuid.uuid4())

    user.refresh_from_db()
    assert user.credit_balance == 0
    assert CreditLedger.objects.filter(user=user, reason="CONSUME").count() == 1
    assert observed_locks == [True, True]


@pytest.mark.django_db
def test_refund_quota_for_job_is_idempotent_across_sources():
    from billing.models import CreditLedger
    from billing.quota import refund_quota_for_job

    user_model = get_user_model()

    credit_user = user_model.objects.create_user(
        username="refund_credit",
        email="refund_credit@example.com",
        free_trial_used=True,
        credit_balance=0,
    )
    credit_job_id = uuid.uuid4()
    assert refund_quota_for_job(credit_user.id, "CREDIT", credit_job_id) is True
    assert refund_quota_for_job(credit_user.id, "CREDIT", credit_job_id) is False

    credit_user.refresh_from_db()
    assert credit_user.credit_balance == 1
    refund_entries = CreditLedger.objects.filter(
        user=credit_user, job_id=credit_job_id, reason="REFUND"
    )
    assert refund_entries.count() == 1
    assert refund_entries.first().delta == 1

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            CreditLedger.objects.create(
                user=credit_user, delta=1, reason="REFUND", job_id=credit_job_id
            )

    free_user = user_model.objects.create_user(
        username="refund_free",
        email="refund_free@example.com",
        free_trial_used=True,
        credit_balance=0,
    )
    free_job_id = uuid.uuid4()
    assert refund_quota_for_job(free_user.id, "FREE", free_job_id) is True
    assert refund_quota_for_job(free_user.id, "FREE", free_job_id) is False

    free_user.refresh_from_db()
    assert free_user.free_trial_used is False
    free_ledger = CreditLedger.objects.get(user=free_user, job_id=free_job_id, reason="REFUND")
    assert free_ledger.delta == 0

    sub_user = user_model.objects.create_user(
        username="refund_sub",
        email="refund_sub@example.com",
        subscription_plan="WEEKLY",
        subscription_expires_at=timezone.now() + timedelta(days=5),
    )
    sub_job_id = uuid.uuid4()
    assert refund_quota_for_job(sub_user.id, "SUBSCRIPTION", sub_job_id) is True
    assert refund_quota_for_job(sub_user.id, "SUBSCRIPTION", sub_job_id) is False
    sub_ledger = CreditLedger.objects.get(user=sub_user, job_id=sub_job_id, reason="REFUND")
    assert sub_ledger.delta == 0


@pytest.mark.django_db
def test_payment_order_model_defaults():
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="buyer", email="buyer@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="INV-TEST-001",
        package_code="CREDIT_1",
        amount_idr=5000,
    )
    assert isinstance(order.id, uuid.UUID)
    assert order.status == "PENDING"
    assert order.payment_url == ""
    assert order.raw_webhook_payload is None
    assert order.paid_at is None
    assert order.created_at is not None


@pytest.mark.django_db
def test_get_today_subscription_job_count_uses_jakarta_day_boundaries(monkeypatch):
    from django.apps import apps

    from billing.quota import get_today_subscription_job_count

    user = get_user_model().objects.create_user(username="tz_user", email="tz@example.com")
    captured = {}

    class FakeQS:
        def exclude(self, **kwargs):
            captured["exclude"] = kwargs
            return self

        def count(self):
            return 3

    class FakeManager:
        def filter(self, **kwargs):
            captured["filter"] = kwargs
            return FakeQS()

    class FakeAnalysisJob:
        objects = FakeManager()

    monkeypatch.setattr(apps, "is_installed", lambda label: label == "analyzer" or label in {"accounts", "billing"})
    monkeypatch.setattr(apps, "get_model", lambda app_label, model_name: FakeAnalysisJob)
    # 2026-12-16 17:30 UTC == 2026-12-17 00:30 Asia/Jakarta
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 16, 17, 30, tzinfo=dt_timezone.utc))

    count = get_today_subscription_job_count(user)
    jakarta = ZoneInfo("Asia/Jakarta")
    assert count == 3
    assert captured["filter"] == {
        "user": user,
        "quota_source": "SUBSCRIPTION",
        "created_at__gte": datetime(2026, 12, 17, 0, 0, tzinfo=jakarta),
        "created_at__lt": datetime(2026, 12, 18, 0, 0, tzinfo=jakarta),
    }
    assert captured["exclude"] == {"status": "FAILED"}


@pytest.mark.django_db
def test_refund_quota_handles_string_uuid_and_rejects_invalid_source():
    from billing.quota import QuotaError, refund_quota_for_job

    user = get_user_model().objects.create_user(
        username="str_refund",
        email="str_refund@example.com",
        free_trial_used=True,
        credit_balance=0,
    )
    job_id_str = str(uuid.uuid4())
    assert refund_quota_for_job(user.id, "CREDIT", job_id_str) is True
    assert refund_quota_for_job(user.id, "CREDIT", job_id_str) is False

    user.refresh_from_db()
    assert user.credit_balance == 1

    with pytest.raises(QuotaError):
        refund_quota_for_job(user.id, "UNKNOWN", uuid.uuid4())

