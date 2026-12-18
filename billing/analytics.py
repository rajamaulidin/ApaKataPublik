from django.contrib.auth import get_user_model
from django.db.models import Count

from billing.constants import PACKAGES, STOREFRONT_PACKAGE_CODES
from billing.models import PaymentOrder


def _pct(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round((numerator / denominator) * 100.0, 2)


def _estimate_gateway_fee_idr(amount_idr: int) -> int:
    """Estimate QRIS gateway fee + 11% VAT (Rp 1.110 flat for <= Rp 100k, 0.777% above)."""
    if amount_idr <= 100_000:
        return 1110
    return int(round(amount_idr * 0.00777))


def build_conversion_analytics() -> dict:
    """Compute real-time free-trial-to-paid conversion & package breakdown for non-staff users."""
    user_model = get_user_model()
    non_staff_users = user_model.objects.filter(is_staff=False, is_superuser=False)

    total_users = non_staff_users.count()
    trial_user_ids = set(
        non_staff_users.filter(free_trial_used=True).values_list("id", flat=True)
    )
    trial_used_users = len(trial_user_ids)

    non_staff_orders = PaymentOrder.objects.filter(
        user__is_staff=False,
        user__is_superuser=False,
    )
    status_counts = {status: 0 for status, _ in PaymentOrder.Status.choices}
    for row in non_staff_orders.values("status").annotate(total=Count("id")):
        status_counts[row["status"]] = int(row["total"])

    paid_orders = list(
        non_staff_orders.filter(status=PaymentOrder.Status.PAID)
        .order_by("paid_at", "created_at")
        .values("user_id", "package_code", "amount_idr")
    )

    paid_user_ids: set[int] = set()
    user_order_counts: dict[int, int] = {}
    first_purchase_by_user: dict[int, str] = {}
    package_order_counts: dict[str, int] = {}
    package_buyer_ids: dict[str, set[int]] = {}
    package_revenue: dict[str, int] = {}

    gross_revenue_idr = 0
    estimated_fee_idr = 0

    for order in paid_orders:
        uid = int(order["user_id"])
        code = str(order["package_code"])
        amount = int(order["amount_idr"])

        paid_user_ids.add(uid)
        user_order_counts[uid] = user_order_counts.get(uid, 0) + 1
        if uid not in first_purchase_by_user:
            first_purchase_by_user[uid] = code

        package_order_counts[code] = package_order_counts.get(code, 0) + 1
        package_buyer_ids.setdefault(code, set()).add(uid)
        package_revenue[code] = package_revenue.get(code, 0) + amount

        gross_revenue_idr += amount
        estimated_fee_idr += _estimate_gateway_fee_idr(amount)

    paid_users = len(paid_user_ids)
    trial_to_paid_ids = trial_user_ids & paid_user_ids
    trial_to_paid_users = len(trial_to_paid_ids)
    repeat_buyers = sum(1 for cnt in user_order_counts.values() if cnt >= 2)

    # First-purchase classification among free-trial users who converted (mutually exclusive)
    first_single_users = 0
    first_bundle_users = 0
    first_legacy_sub_users = 0
    for uid in trial_to_paid_ids:
        first_code = first_purchase_by_user.get(uid, "")
        category = PACKAGES.get(first_code, {}).get("category", "OTHER")
        if category == "SINGLE":
            first_single_users += 1
        elif category == "BUNDLE":
            first_bundle_users += 1
        elif category == "SUBSCRIPTION":
            first_legacy_sub_users += 1

    # Also compute unique buyers by category across all paid users (and trial users)
    single_buyer_ids = set()
    bundle_buyer_ids = set()
    legacy_sub_buyer_ids = set()
    for code, buyers in package_buyer_ids.items():
        cat = PACKAGES.get(code, {}).get("category")
        if cat == "SINGLE":
            single_buyer_ids |= buyers
        elif cat == "BUNDLE":
            bundle_buyer_ids |= buyers
        elif cat == "SUBSCRIPTION":
            legacy_sub_buyer_ids |= buyers

    # Package-by-package rows: always show storefront packages, plus legacy packages only if used
    ordered_codes = list(STOREFRONT_PACKAGE_CODES)
    for code in package_order_counts:
        if code not in ordered_codes:
            ordered_codes.append(code)

    package_rows = []
    for code in ordered_codes:
        pkg = PACKAGES.get(code, {})
        buyers = package_buyer_ids.get(code, set())
        trial_buyers = buyers & trial_user_ids
        package_rows.append(
            {
                "code": code,
                "name": pkg.get("name", code),
                "category": pkg.get("category", "OTHER"),
                "paid_orders": package_order_counts.get(code, 0),
                "unique_buyers": len(buyers),
                "trial_buyers": len(trial_buyers),
                "pct_of_trial": _pct(len(trial_buyers), trial_used_users),
                "pct_of_buyers": _pct(len(buyers), paid_users),
                "revenue_idr": package_revenue.get(code, 0),
            }
        )

    return {
        "total_users": total_users,
        "trial_used_users": trial_used_users,
        "paid_users": paid_users,
        "trial_to_paid_users": trial_to_paid_users,
        "trial_to_paid_rate": _pct(trial_to_paid_users, trial_used_users),
        "overall_paid_rate": _pct(paid_users, total_users),
        "repeat_buyers": repeat_buyers,
        "repeat_buyer_rate": _pct(repeat_buyers, paid_users),
        "first_single_users": first_single_users,
        "first_single_pct_of_trial": _pct(first_single_users, trial_used_users),
        "first_single_pct_of_converted": _pct(first_single_users, trial_to_paid_users),
        "first_bundle_users": first_bundle_users,
        "first_bundle_pct_of_trial": _pct(first_bundle_users, trial_used_users),
        "first_bundle_pct_of_converted": _pct(first_bundle_users, trial_to_paid_users),
        "first_legacy_sub_users": first_legacy_sub_users,
        "first_legacy_sub_pct_of_trial": _pct(first_legacy_sub_users, trial_used_users),
        "single_buyers": len(single_buyer_ids),
        "bundle_buyers": len(bundle_buyer_ids),
        "legacy_sub_buyers": len(legacy_sub_buyer_ids),
        "package_rows": package_rows,
        "status_counts": status_counts,
        "gross_revenue_idr": gross_revenue_idr,
        "estimated_fee_idr": estimated_fee_idr,
        "estimated_net_idr": max(0, gross_revenue_idr - estimated_fee_idr),
    }
