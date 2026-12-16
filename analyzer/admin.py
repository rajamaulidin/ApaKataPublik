from django.contrib import admin

from analyzer.models import AnalysisJob


@admin.register(AnalysisJob)
class AnalysisJobAdmin(admin.ModelAdmin):
    """Admin configuration for comment sentiment analysis jobs."""

    list_display = (
        "id",
        "user",
        "platform",
        "source_id",
        "quota_source",
        "status",
        "progress_percent",
        "clean_count",
        "created_at",
        "completed_at",
        "refunded_at",
    )
    list_filter = ("platform", "status", "quota_source", "sort_order")
    search_fields = ("id", "source_id", "source_title", "source_url", "user__email", "user__username")
    readonly_fields = ("id", "created_at", "completed_at", "assets_expired_at", "refunded_at")
