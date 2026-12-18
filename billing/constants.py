SUBSCRIPTION_DAILY_LIMIT = 5
PAYMENT_DUE_MINUTES = 30
PAYMENT_EXPIRE_GRACE_MINUTES = 5

QUOTA_CAPS = {
    "FREE": 500,
    "CREDIT": 5000,
    "SUBSCRIPTION": 5000,
}

STOREFRONT_PACKAGE_CODES = ("CREDIT_1", "RISET_5", "PRO_20")

PACKAGES = {
    "CREDIT_1": {
        "code": "CREDIT_1",
        "name": "1x Kredit Analisis",
        "amount_idr": 5000,
        "credits": 1,
        "duration_days": 0,
        "max_comments": 5000,
        "daily_limit": None,
        "category": "SINGLE",
    },
    "RISET_5": {
        "code": "RISET_5",
        "name": "Paket Riset (5x Kredit)",
        "amount_idr": 20000,
        "credits": 5,
        "duration_days": 0,
        "max_comments": 5000,
        "daily_limit": None,
        "category": "BUNDLE",
    },
    "PRO_20": {
        "code": "PRO_20",
        "name": "Paket Pro (20x Kredit)",
        "amount_idr": 60000,
        "credits": 20,
        "duration_days": 0,
        "max_comments": 5000,
        "daily_limit": None,
        "category": "BUNDLE",
    },
    # Legacy time-based plans kept strictly for historical orders & in-flight webhook compatibility
    "WEEKLY": {
        "code": "WEEKLY",
        "name": "Langganan Mingguan (Legacy)",
        "amount_idr": 20000,
        "credits": 0,
        "duration_days": 7,
        "max_comments": 5000,
        "daily_limit": SUBSCRIPTION_DAILY_LIMIT,
        "category": "SUBSCRIPTION",
    },
    "MONTHLY": {
        "code": "MONTHLY",
        "name": "Langganan Bulanan (Legacy)",
        "amount_idr": 60000,
        "credits": 0,
        "duration_days": 30,
        "max_comments": 5000,
        "daily_limit": SUBSCRIPTION_DAILY_LIMIT,
        "category": "SUBSCRIPTION",
    },
}
