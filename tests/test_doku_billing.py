import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
import responses
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models.query import QuerySet
from django.test import override_settings
from django.utils import timezone


def _sign_webhook(body_dict: dict, secret_key: str, client_id: str = "MCH-TEST", request_id: str = "req-123", timestamp: str | None = None, target: str = "/billing/webhooks/doku/") -> tuple[bytes, dict[str, str]]:
    from billing.doku import generate_doku_signature

    resolved_ts = timestamp or timezone.now().astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw_body = json.dumps(body_dict, separators=(",", ":")).encode("utf-8")
    _, signature = generate_doku_signature(
        client_id=client_id,
        request_id=request_id,
        request_timestamp=resolved_ts,
        request_target=target,
        raw_body=raw_body,
        secret_key=secret_key,
    )
    headers = {
        "HTTP_CLIENT_ID": client_id,
        "HTTP_REQUEST_ID": request_id,
        "HTTP_REQUEST_TIMESTAMP": resolved_ts,
        "HTTP_SIGNATURE": signature,
    }
    return raw_body, headers


def test_doku_settings_defaults():
    assert hasattr(settings, "DOKU_CLIENT_ID")
    assert hasattr(settings, "DOKU_SECRET_KEY")
    assert settings.DOKU_BASE_URL == "https://api-sandbox.doku.com"


def test_generate_doku_signature_matches_spec():
    from billing.doku import generate_doku_signature, verify_doku_signature

    client_id = "MCH-123456"
    request_id = "req-abc-001"
    request_timestamp = "2026-12-16T12:00:00Z"
    request_target = "/checkout/v1/payment"
    raw_body = b'{"order":{"amount":5000,"invoice_number":"INV-1"}}'
    secret_key = "super-secret-doku-key"

    expected_digest = base64.b64encode(hashlib.sha256(raw_body).digest()).decode("ascii")
    expected_component = (
        f"Client-Id:{client_id}\n"
        f"Request-Id:{request_id}\n"
        f"Request-Timestamp:{request_timestamp}\n"
        f"Request-Target:{request_target}\n"
        f"Digest:{expected_digest}"
    )
    expected_sig = "HMACSHA256=" + base64.b64encode(
        hmac.new(secret_key.encode("utf-8"), expected_component.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")

    digest, signature = generate_doku_signature(
        client_id=client_id,
        request_id=request_id,
        request_timestamp=request_timestamp,
        request_target=request_target,
        raw_body=raw_body,
        secret_key=secret_key,
    )

    assert digest == expected_digest
    assert signature == expected_sig

    headers = {
        "Client-Id": client_id,
        "Request-Id": request_id,
        "Request-Timestamp": request_timestamp,
        "Signature": signature,
    }
    assert verify_doku_signature(headers, raw_body, request_target, secret_key) is True
    assert verify_doku_signature({"client-id": client_id, "request-id": request_id, "request-timestamp": request_timestamp, "signature": signature}, raw_body, request_target, secret_key) is True
    assert verify_doku_signature(headers, raw_body + b" ", request_target, secret_key) is False
    assert verify_doku_signature(headers, raw_body, request_target, "wrong-secret") is False
    assert verify_doku_signature({}, raw_body, request_target, secret_key) is False
    assert verify_doku_signature(headers, raw_body, request_target, "") is False


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-TEST-CLIENT",
    DOKU_SECRET_KEY="SK-TEST-SECRET",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@responses.activate
def test_checkout_create_calls_doku_qris_only_and_redirects(client):
    from billing.doku import verify_doku_signature
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(
        username="buyer1",
        email="buyer1@example.com",
        first_name="Budi",
        last_name="Santoso",
    )
    client.force_login(user)

    checkout_url = "https://sandbox.doku.com/checkout/qris/INV-TEST-URL"
    responses.add(
        responses.POST,
        "https://api-sandbox.doku.com/checkout/v1/payment",
        json={"response": {"payment": {"url": checkout_url}}},
        status=200,
    )

    resp = client.post("/billing/checkout/CREDIT_1/")
    assert resp.status_code == 302
    assert resp["Location"] == checkout_url

    order = PaymentOrder.objects.get(user=user)
    assert order.package_code == "CREDIT_1"
    assert order.amount_idr == 9000
    assert order.status == PaymentOrder.Status.PENDING
    assert order.payment_url == checkout_url

    assert len(responses.calls) == 1
    sent_req = responses.calls[0].request
    sent_payload = json.loads(sent_req.body.decode("utf-8"))
    assert sent_payload["order"]["amount"] == 9000
    assert sent_payload["order"]["invoice_number"] == order.invoice_number
    assert sent_payload["payment"]["payment_due_date"] == 30
    assert sent_payload["payment"]["payment_method_types"] == ["QRIS"]
    assert verify_doku_signature(
        sent_req.headers,
        sent_req.body,
        "/checkout/v1/payment",
        "SK-TEST-SECRET",
    ) is True


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_checkout_create_requires_login_and_valid_package(client):
    anon_resp = client.post("/billing/checkout/CREDIT_1/")
    assert anon_resp.status_code == 302
    assert "/accounts/login/" in anon_resp["Location"]

    user = get_user_model().objects.create_user(username="buyer2", email="buyer2@example.com")
    client.force_login(user)
    bad_resp = client.post("/billing/checkout/INVALID_PLAN/")
    assert bad_resp.status_code == 404


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_rejects_invalid_signature(client):
    from billing.models import CreditLedger, PaymentOrder

    user = get_user_model().objects.create_user(username="wh_bad_sig", email="badsig@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-SIG-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )

    payload = {
        "order": {"invoice_number": order.invoice_number, "amount": 5000},
        "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
    }
    raw_body, headers = _sign_webhook(payload, secret_key="WRONG-SECRET")

    resp = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        **headers,
    )
    assert resp.status_code == 403

    order.refresh_from_db()
    user.refresh_from_db()
    assert order.status == PaymentOrder.Status.PENDING
    assert user.credit_balance == 0
    assert CreditLedger.objects.filter(user=user).count() == 0


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_rejects_amount_mismatch(client):
    from billing.models import CreditLedger, PaymentOrder

    user = get_user_model().objects.create_user(username="wh_bad_amt", email="badamt@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-AMT-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )

    payload = {
        "order": {"invoice_number": order.invoice_number, "amount": 1000},
        "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
    }
    raw_body, headers = _sign_webhook(payload, secret_key="SK-TEST")

    resp = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        **headers,
    )
    assert resp.status_code == 400

    order.refresh_from_db()
    user.refresh_from_db()
    assert order.status == PaymentOrder.Status.PENDING
    assert user.credit_balance == 0
    assert CreditLedger.objects.filter(user=user).count() == 0


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_settles_credit_1_and_is_idempotent(client, monkeypatch):
    from billing.models import CreditLedger, PaymentOrder

    user_model = get_user_model()
    user = user_model.objects.create_user(username="wh_credit", email="credit@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-CREDIT-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )

    observed_order_locks = []
    orig_select_for_update = QuerySet.select_for_update

    def spy_select_for_update(self, *args, **kwargs):
        if self.model is PaymentOrder:
            observed_order_locks.append(connection.in_atomic_block)
        return orig_select_for_update(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy_select_for_update)

    payload = {
        "order": {"invoice_number": order.invoice_number, "amount": 5000},
        "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
    }
    raw_body, headers = _sign_webhook(payload, secret_key="SK-TEST")

    resp1 = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        **headers,
    )
    assert resp1.status_code == 200

    order.refresh_from_db()
    user.refresh_from_db()
    assert order.status == PaymentOrder.Status.PAID
    assert order.paid_at is not None
    assert order.raw_webhook_payload == payload
    assert user.credit_balance == 1

    ledger_qs = CreditLedger.objects.filter(user=user, order=order, reason=CreditLedger.Reason.PURCHASE)
    assert ledger_qs.count() == 1
    assert ledger_qs.first().delta == 1

    # Replay exact same webhook: must return 200 and NOT double-credit
    resp2 = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        **headers,
    )
    assert resp2.status_code == 200

    user.refresh_from_db()
    assert user.credit_balance == 1
    assert ledger_qs.count() == 1
    assert observed_order_locks == [True, True]


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_extends_weekly_and_monthly_subscription_stacking(client, monkeypatch):
    from billing.models import PaymentOrder

    fixed_now = datetime(2026, 12, 16, 10, 0, 0, tzinfo=dt_timezone.utc)
    monkeypatch.setattr(timezone, "now", lambda: fixed_now)

    user = get_user_model().objects.create_user(username="wh_sub", email="sub@example.com")
    weekly_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-WEEKLY-01",
        package_code="WEEKLY",
        amount_idr=20000,
    )
    raw_w, headers_w = _sign_webhook(
        {
            "order": {"invoice_number": weekly_order.invoice_number, "amount": 20000},
            "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
        },
        secret_key="SK-TEST",
        request_id="req-weekly",
    )
    resp_w = client.post("/billing/webhooks/doku/", data=raw_w, content_type="application/json", **headers_w)
    assert resp_w.status_code == 200

    user.refresh_from_db()
    assert user.subscription_plan == "WEEKLY"
    assert user.subscription_expires_at == fixed_now + timedelta(days=7)

    # Buy MONTHLY 2 days later while WEEKLY still has 5 days left -> stacks +30d onto future expiry
    later_now = fixed_now + timedelta(days=2)
    monkeypatch.setattr(timezone, "now", lambda: later_now)

    monthly_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-MONTHLY-01",
        package_code="MONTHLY",
        amount_idr=60000,
    )
    raw_m, headers_m = _sign_webhook(
        {
            "order": {"invoice_number": monthly_order.invoice_number, "amount": 60000},
            "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
        },
        secret_key="SK-TEST",
        request_id="req-monthly",
    )
    resp_m = client.post("/billing/webhooks/doku/", data=raw_m, content_type="application/json", **headers_m)
    assert resp_m.status_code == 200

    user.refresh_from_db()
    assert user.subscription_plan == "MONTHLY"
    assert user.subscription_expires_at == fixed_now + timedelta(days=37)

    # If subscription already expired in the past, new WEEKLY starts from now + 7d (not past expiry)
    expired_now = fixed_now + timedelta(days=50)
    monkeypatch.setattr(timezone, "now", lambda: expired_now)

    renew_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-RENEW-01",
        package_code="WEEKLY",
        amount_idr=20000,
    )
    raw_r, headers_r = _sign_webhook(
        {
            "order": {"invoice_number": renew_order.invoice_number, "amount": 20000},
            "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
        },
        secret_key="SK-TEST",
        request_id="req-renew",
    )
    resp_r = client.post("/billing/webhooks/doku/", data=raw_r, content_type="application/json", **headers_r)
    assert resp_r.status_code == 200

    user.refresh_from_db()
    assert user.subscription_plan == "WEEKLY"
    assert user.subscription_expires_at == expired_now + timedelta(days=7)


@pytest.mark.django_db
def test_langganan_page_shows_qris_only_without_doku_mention(client):
    from billing.models import PaymentOrder

    anon_resp = client.get("/langganan/")
    assert anon_resp.status_code == 302
    assert "/accounts/login/" in anon_resp["Location"]

    user = get_user_model().objects.create_user(username="pricing_user", email="pricing@example.com")
    PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-HIST-001",
        package_code="CREDIT_1",
        amount_idr=5000,
        status=PaymentOrder.Status.PENDING,
        payment_url="https://api-sandbox.doku.com/checkout/v1/payment/c/sample",
    )
    client.force_login(user)

    resp = client.get("/langganan/")
    assert resp.status_code == 200

    html = resp.content.decode("utf-8")
    assert "Langganan" in html
    assert "QRIS" in html
    assert "9.000" in html
    assert "25.000" in html
    assert "75.000" in html
    assert "AKP-HIST-001" in html
    assert "doku" not in html.lower()
    assert "harga" not in html.lower()


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-TEST-CLIENT",
    DOKU_SECRET_KEY="SK-TEST-SECRET",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@responses.activate
def test_checkout_create_marks_order_failed_on_upstream_error(client):
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="buyer_err", email="err@example.com")
    client.force_login(user)

    responses.add(
        responses.POST,
        "https://api-sandbox.doku.com/checkout/v1/payment",
        json={"error": "gateway error"},
        status=502,
    )

    resp = client.post("/billing/checkout/RISET_5/", follow=True)
    assert resp.status_code == 200
    order = PaymentOrder.objects.get(user=user)
    assert order.status == PaymentOrder.Status.FAILED
    assert "doku" not in resp.content.decode("utf-8").lower()


@pytest.mark.django_db
def test_simulate_doku_webhook_command_debug_guard_and_settlement():
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="sim_user", email="sim@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-SIM-001",
        package_code="CREDIT_1",
        amount_idr=5000,
    )

    with override_settings(DEBUG=False):
        with pytest.raises(CommandError, match="DEBUG"):
            call_command("simulate_doku_webhook", order.invoice_number)

    order.refresh_from_db()
    user.refresh_from_db()
    assert order.status == PaymentOrder.Status.PENDING
    assert user.credit_balance == 0

    with override_settings(DEBUG=True):
        call_command("simulate_doku_webhook", order.invoice_number)

    order.refresh_from_db()
    user.refresh_from_db()
    assert order.status == PaymentOrder.Status.PAID
    assert user.credit_balance == 1


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_marks_expired_or_failed_without_crediting(client):
    from billing.models import CreditLedger, PaymentOrder

    user = get_user_model().objects.create_user(username="wh_exp", email="exp@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-EXP-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )

    payload = {
        "order": {"invoice_number": order.invoice_number, "amount": 5000},
        "transaction": {"status": "EXPIRED", "payment_channel": "QRIS"},
    }
    raw_body, headers = _sign_webhook(payload, secret_key="SK-TEST")

    resp = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        **headers,
    )
    assert resp.status_code == 200

    order.refresh_from_db()
    user.refresh_from_db()
    assert order.status == PaymentOrder.Status.EXPIRED
    assert order.paid_at is None
    assert user.credit_balance == 0
    assert CreditLedger.objects.filter(user=user).count() == 0


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_rejects_non_ascii_signature_header_with_403(client):
    from billing.doku import verify_doku_signature
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="wh_nonascii", email="nonascii@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-NONASCII-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )

    payload = {
        "order": {"invoice_number": order.invoice_number, "amount": 5000},
        "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
    }
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    assert (
        verify_doku_signature(
            {
                "Client-Id": "MCH-TEST",
                "Request-Id": "req-nonascii",
                "Request-Timestamp": "2026-12-16T10:00:00Z",
                "Signature": "HMACSHA256=éñ",
            },
            raw_body,
            "/billing/webhooks/doku/",
            "SK-TEST",
        )
        is False
    )

    resp = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        HTTP_CLIENT_ID="MCH-TEST",
        HTTP_REQUEST_ID="req-nonascii",
        HTTP_REQUEST_TIMESTAMP="2026-12-16T10:00:00Z",
        HTTP_SIGNATURE="HMACSHA256=éñ",
    )
    assert resp.status_code == 403
    order.refresh_from_db()
    assert order.status == PaymentOrder.Status.PENDING


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="", DOKU_SECRET_KEY="")
def test_checkout_fails_fast_when_doku_credentials_not_configured(client, monkeypatch):
    import requests as requests_lib

    from billing.doku import DokuError, create_checkout_session
    from billing.models import PaymentOrder

    def fail_if_http_called(*args, **kwargs):
        raise AssertionError("HTTP request must not be sent when credentials are missing")

    monkeypatch.setattr(requests_lib, "post", fail_if_http_called)

    user = get_user_model().objects.create_user(username="no_creds", email="nocreds@example.com")
    direct_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-NOCRED-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )
    with pytest.raises(DokuError, match="DOKU credentials are not configured"):
        create_checkout_session(direct_order, "https://apakatapublik.id/langganan/")

    client.force_login(user)
    resp = client.post("/billing/checkout/CREDIT_1/")
    assert resp.status_code == 302
    assert resp["Location"] == "/langganan/"

    view_order = PaymentOrder.objects.exclude(pk=direct_order.pk).get(user=user)
    assert view_order.status == PaymentOrder.Status.FAILED


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-TEST-CLIENT",
    DOKU_SECRET_KEY="SK-TEST-SECRET",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@pytest.mark.parametrize(
    "bad_response_kwargs",
    [
        {"json": {"response": None}},
        {"json": {"response": {"payment": None}}},
        {"json": ["unexpected-list"]},
        {"body": b"not-valid-json", "content_type": "text/plain"},
    ],
)
@responses.activate
def test_checkout_create_handles_malformed_or_null_json_gracefully(client, bad_response_kwargs):
    from billing.doku import DokuError, create_checkout_session
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="bad_json_buyer", email="badjson@example.com")
    direct_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-BADJSON-DIRECT",
        package_code="CREDIT_1",
        amount_idr=5000,
    )
    responses.add(
        responses.POST,
        "https://api-sandbox.doku.com/checkout/v1/payment",
        status=200,
        **bad_response_kwargs,
    )
    with pytest.raises(DokuError):
        create_checkout_session(direct_order, "https://apakatapublik.id/langganan/")

    client.force_login(user)

    responses.add(
        responses.POST,
        "https://api-sandbox.doku.com/checkout/v1/payment",
        status=200,
        **bad_response_kwargs,
    )

    resp = client.post("/billing/checkout/CREDIT_1/")
    assert resp.status_code == 302
    assert resp["Location"] == "/langganan/"

    view_order = PaymentOrder.objects.exclude(pk=direct_order.pk).get(user=user)
    assert view_order.status == PaymentOrder.Status.FAILED


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-REAL", DOKU_SECRET_KEY="SK-TEST")
def test_webhook_rejects_mismatched_client_id_with_403(client):
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="wh_bad_cid", email="badcid@example.com")
    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-TEST-CID-01",
        package_code="CREDIT_1",
        amount_idr=5000,
    )
    payload = {
        "order": {"invoice_number": order.invoice_number, "amount": 5000},
        "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
    }
    raw_body, headers = _sign_webhook(payload, secret_key="SK-TEST", client_id="MCH-WRONG")

    resp = client.post(
        "/billing/webhooks/doku/",
        data=raw_body,
        content_type="application/json",
        **headers,
    )
    assert resp.status_code == 403
    order.refresh_from_db()
    assert order.status == PaymentOrder.Status.PENDING


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-TEST-RL",
    DOKU_SECRET_KEY="SK-TEST-RL",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@responses.activate
def test_checkout_create_is_rate_limited(client):
    from django.core.cache import cache

    cache.clear()
    try:
        user = get_user_model().objects.create_user(username="buyer_rl", email="buyerrl@example.com")
        client.force_login(user)

        for _ in range(10):
            responses.add(
                responses.POST,
                "https://api-sandbox.doku.com/checkout/v1/payment",
                json={"response": {"payment": {"url": "https://sandbox.doku.com/checkout/qris/ok"}}},
                status=200,
            )
            resp = client.post("/billing/checkout/CREDIT_1/")
            assert resp.status_code == 302

        blocked = client.post("/billing/checkout/CREDIT_1/")
        assert blocked.status_code == 429
    finally:
        cache.clear()


@pytest.mark.django_db
def test_local_qris_simulation_flow_and_production_lock(client):
    from django.core.cache import cache
    from billing.models import CreditLedger, PaymentOrder

    cache.clear()
    try:
        owner = get_user_model().objects.create_user(username="sim_qris_owner", email="simqris@example.com")
        other = get_user_model().objects.create_user(username="sim_qris_other", email="simother@example.com")
        client.force_login(owner)

        with override_settings(
            DEBUG=True,
            LOCAL_PAYMENT_SIMULATION=True,
            DOKU_CLIENT_ID="",
            DOKU_SECRET_KEY="",
        ):
            resp = client.post("/billing/checkout/CREDIT_1/")
            assert resp.status_code == 302
            order = PaymentOrder.objects.get(user=owner)
            assert resp["Location"] == f"/billing/simulate/{order.invoice_number}/"
            assert order.status == PaymentOrder.Status.PENDING

            sim_get = client.get(resp["Location"])
            assert sim_get.status_code == 200
            sim_html = sim_get.content.decode("utf-8")
            assert order.invoice_number in sim_html
            assert "QRIS" in sim_html
            assert "doku" not in sim_html.lower()
            assert "harga" not in sim_html.lower()

            # Anti-IDOR: another user cannot access or settle owner's simulated invoice
            client.force_login(other)
            assert client.get(resp["Location"]).status_code == 404
            assert client.post(resp["Location"], {"tx_status": "SUCCESS"}).status_code == 404

            # Owner simulates successful QRIS settlement
            client.force_login(owner)
            sim_post = client.post(resp["Location"], {"tx_status": "SUCCESS"})
            assert sim_post.status_code == 302
            assert sim_post["Location"] == "/langganan/"

            order.refresh_from_db()
            owner.refresh_from_db()
            assert order.status == PaymentOrder.Status.PAID
            assert owner.credit_balance == 1
            assert CreditLedger.objects.filter(
                user=owner, order=order, reason=CreditLedger.Reason.PURCHASE, delta=1
            ).exists()

            # Expired simulation must not add quota
            resp_exp = client.post("/billing/checkout/RISET_5/")
            assert resp_exp.status_code == 302
            exp_order = PaymentOrder.objects.exclude(pk=order.pk).get(user=owner)
            exp_post = client.post(f"/billing/simulate/{exp_order.invoice_number}/", {"tx_status": "EXPIRED"})
            assert exp_post.status_code == 302
            exp_order.refresh_from_db()
            owner.refresh_from_db()
            assert exp_order.status == PaymentOrder.Status.EXPIRED
            assert owner.credit_balance == 1

        # Strictly locked off when DEBUG=False even if LOCAL_PAYMENT_SIMULATION=True
        with override_settings(DEBUG=False, LOCAL_PAYMENT_SIMULATION=True):
            assert client.get(f"/billing/simulate/{order.invoice_number}/").status_code == 404
    finally:
        cache.clear()


@pytest.mark.django_db
def test_expire_pending_orders_marks_only_stale_pending_orders_and_is_scheduled():
    from billing.models import PaymentOrder
    from billing.tasks import expire_pending_orders

    user = get_user_model().objects.create_user(username="exp_task_user", email="exptask@example.com")
    stale_pending = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-STALE-01",
        package_code="CREDIT_1",
        amount_idr=5000,
        status=PaymentOrder.Status.PENDING,
    )
    PaymentOrder.objects.filter(pk=stale_pending.pk).update(
        created_at=timezone.now() - timedelta(minutes=40)
    )

    fresh_pending = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-FRESH-01",
        package_code="CREDIT_1",
        amount_idr=5000,
        status=PaymentOrder.Status.PENDING,
    )
    paid_old = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-PAID-01",
        package_code="CREDIT_1",
        amount_idr=5000,
        status=PaymentOrder.Status.PAID,
    )
    PaymentOrder.objects.filter(pk=paid_old.pk).update(
        created_at=timezone.now() - timedelta(minutes=120)
    )

    expired_count = expire_pending_orders()
    assert expired_count == 1

    stale_pending.refresh_from_db()
    fresh_pending.refresh_from_db()
    paid_old.refresh_from_db()
    assert stale_pending.status == PaymentOrder.Status.EXPIRED
    assert fresh_pending.status == PaymentOrder.Status.PENDING
    assert paid_old.status == PaymentOrder.Status.PAID

    beat_tasks = [entry.get("task") for entry in settings.CELERY_BEAT_SCHEDULE.values()]
    assert "billing.tasks.expire_pending_orders" in beat_tasks


@pytest.mark.django_db
@override_settings(DOKU_CLIENT_ID="MCH-TEST", DOKU_SECRET_KEY="SK-TEST")
def test_bundle_packages_riset_and_pro_credit_settlement_and_legacy_checkout_404(client):
    from billing.models import CreditLedger, PaymentOrder

    user = get_user_model().objects.create_user(username="bundle_buyer", email="bundle@example.com")
    client.force_login(user)

    # Discontinued time-based plans cannot be checked out anew
    assert client.post("/billing/checkout/WEEKLY/").status_code == 404
    assert client.post("/billing/checkout/MONTHLY/").status_code == 404

    riset_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-RISET-01",
        package_code="RISET_5",
        amount_idr=25000,
    )
    raw_r, hdr_r = _sign_webhook(
        {
            "order": {"invoice_number": riset_order.invoice_number, "amount": 25000},
            "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
        },
        secret_key="SK-TEST",
        request_id="req-riset",
    )
    assert client.post("/billing/webhooks/doku/", data=raw_r, content_type="application/json", **hdr_r).status_code == 200

    pro_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-PRO-01",
        package_code="PRO_20",
        amount_idr=75000,
    )
    raw_p, hdr_p = _sign_webhook(
        {
            "order": {"invoice_number": pro_order.invoice_number, "amount": 75000},
            "transaction": {"status": "SUCCESS", "payment_channel": "QRIS"},
        },
        secret_key="SK-TEST",
        request_id="req-pro",
    )
    assert client.post("/billing/webhooks/doku/", data=raw_p, content_type="application/json", **hdr_p).status_code == 200

    user.refresh_from_db()
    assert user.credit_balance == 25
    assert user.subscription_expires_at is None
    assert CreditLedger.objects.filter(user=user, order=riset_order, delta=5).exists()
    assert CreditLedger.objects.filter(user=user, order=pro_order, delta=20).exists()


@pytest.mark.django_db
def test_admin_conversion_analytics_access_and_metrics(client):
    from billing.analytics import build_conversion_analytics
    from billing.models import PaymentOrder

    user_model = get_user_model()
    staff = user_model.objects.create_user(username="adm_stat", email="adm@example.com", is_staff=True, free_trial_used=True)
    # 4 non-staff users who used free trial + 1 registered who hasn't used trial
    u1 = user_model.objects.create_user(username="u1", email="u1@example.com", free_trial_used=True)
    u2 = user_model.objects.create_user(username="u2", email="u2@example.com", free_trial_used=True)
    u3 = user_model.objects.create_user(username="u3", email="u3@example.com", free_trial_used=True)
    user_model.objects.create_user(username="u4", email="u4@example.com", free_trial_used=True)
    user_model.objects.create_user(username="u5", email="u5@example.com", free_trial_used=False)

    # Staff test order must be excluded from metrics
    PaymentOrder.objects.create(user=staff, invoice_number="AKP-ADM-1", package_code="PRO_20", amount_idr=60000, status=PaymentOrder.Status.PAID)
    # u1 buys CREDIT_1 first, then repeat buys RISET_5
    PaymentOrder.objects.create(user=u1, invoice_number="AKP-U1-1", package_code="CREDIT_1", amount_idr=5000, status=PaymentOrder.Status.PAID, paid_at=timezone.now() - timedelta(hours=2))
    PaymentOrder.objects.create(user=u1, invoice_number="AKP-U1-2", package_code="RISET_5", amount_idr=20000, status=PaymentOrder.Status.PAID, paid_at=timezone.now() - timedelta(hours=1))
    # u2 buys PRO_20 first
    PaymentOrder.objects.create(user=u2, invoice_number="AKP-U2-1", package_code="PRO_20", amount_idr=60000, status=PaymentOrder.Status.PAID, paid_at=timezone.now())
    # u3 only has an EXPIRED order (not a paid buyer)
    PaymentOrder.objects.create(user=u3, invoice_number="AKP-U3-1", package_code="CREDIT_1", amount_idr=5000, status=PaymentOrder.Status.EXPIRED)

    # Anonymous and non-staff cannot access /admin/statistik/
    assert client.get("/admin/statistik/").status_code == 302
    client.force_login(u1)
    assert client.get("/admin/statistik/").status_code == 302

    # Metrics math check
    m = build_conversion_analytics()
    assert m["total_users"] == 5
    assert m["trial_used_users"] == 4
    assert m["paid_users"] == 2
    assert m["trial_to_paid_users"] == 2
    assert m["trial_to_paid_rate"] == 50.0
    assert m["first_single_users"] == 1
    assert m["first_single_pct_of_trial"] == 25.0
    assert m["first_bundle_users"] == 1
    assert m["first_bundle_pct_of_trial"] == 25.0
    assert m["repeat_buyers"] == 1
    assert m["gross_revenue_idr"] == 85000
    assert m["estimated_fee_idr"] == 3330
    assert m["status_counts"]["PAID"] == 3
    assert m["status_counts"]["EXPIRED"] == 1

    # Staff sees rendered analytics page
    client.force_login(staff)
    resp = client.get("/admin/statistik/")
    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "Statistik Konversi" in html
    assert "50,00%" in html
    assert "85.000" in html


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-TEST",
    DOKU_SECRET_KEY="SK-TEST",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@responses.activate
def test_doku_checkout_rejects_untrusted_redirect_host_and_stale_webhook_in_prod(client):
    from billing.doku import verify_doku_signature
    from billing.models import PaymentOrder

    user = get_user_model().objects.create_user(username="sec_buyer", email="sec@example.com")
    client.force_login(user)

    responses.add(
        responses.POST,
        "https://api-sandbox.doku.com/checkout/v1/payment",
        json={"response": {"payment": {"url": "https://evil.example.com/phish"}}},
        status=200,
    )

    resp = client.post("/billing/checkout/CREDIT_1/")
    assert resp.status_code == 302
    assert resp["Location"] == "/langganan/"
    order = PaymentOrder.objects.get(user=user)
    assert order.status == PaymentOrder.Status.FAILED

    # Stale timestamp must fail when max_age_seconds is enforced
    raw_body, headers = _sign_webhook(
        {"order": {"invoice_number": order.invoice_number, "amount": 9000}, "transaction": {"status": "SUCCESS"}},
        secret_key="SK-TEST",
        timestamp="2020-01-01T00:00:00Z",
    )
    plain_headers = {
        "Client-Id": headers["HTTP_CLIENT_ID"],
        "Request-Id": headers["HTTP_REQUEST_ID"],
        "Request-Timestamp": headers["HTTP_REQUEST_TIMESTAMP"],
        "Signature": headers["HTTP_SIGNATURE"],
    }
    assert verify_doku_signature(
        plain_headers,
        raw_body,
        "/billing/webhooks/doku/",
        "SK-TEST",
        expected_client_id="MCH-TEST",
        max_age_seconds=900,
    ) is False


