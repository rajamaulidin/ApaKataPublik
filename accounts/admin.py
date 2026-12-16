from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from accounts.models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Admin configuration exposing OAuth and quota fields for User."""

    list_display = (
        "username",
        "email",
        "google_id",
        "free_trial_used",
        "credit_balance",
        "subscription_plan",
        "subscription_expires_at",
        "is_staff",
    )
    fieldsets = BaseUserAdmin.fieldsets + (
        (
            "Kuota & OAuth",
            {
                "fields": (
                    "google_id",
                    "free_trial_used",
                    "credit_balance",
                    "subscription_plan",
                    "subscription_expires_at",
                )
            },
        ),
    )
