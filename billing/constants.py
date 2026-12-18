SUBSCRIPTION_DAILY_LIMIT = 5
PAYMENT_DUE_MINUTES = 30
PAYMENT_EXPIRE_GRACE_MINUTES = 5

QUOTA_CAPS = {
    "FREE": 500,
    "CREDIT": 3000,
    "SUBSCRIPTION": 5000,
}

PACKAGES = {
    "CREDIT_1": {
        "code": "CREDIT_1",
        "name": "1x Kredit Analisis",
        "amount_idr": 5000,
        "credits": 1,
        "duration_days": 0,
        "max_comments": 3000,
        "daily_limit": None,
    },
    "WEEKLY": {
        "code": "WEEKLY",
        "name": "Langganan Mingguan",
        "amount_idr": 20000,
        "credits": 0,
        "duration_days": 7,
        "max_comments": 5000,
        "daily_limit": SUBSCRIPTION_DAILY_LIMIT,
    },
    "MONTHLY": {
        "code": "MONTHLY",
        "name": "Langganan Bulanan",
        "amount_idr": 60000,
        "credits": 0,
        "duration_days": 30,
        "max_comments": 5000,
        "daily_limit": SUBSCRIPTION_DAILY_LIMIT,
    },
}
