import uuid

from django.conf import settings
from django.db import models


class AnalysisJob(models.Model):
    """Tracks comment crawling, NLP sentiment labeling, generated assets, and retention lifecycle."""

    class Platform(models.TextChoices):
        YOUTUBE = "YOUTUBE", "YouTube"
        PLAYSTORE = "PLAYSTORE", "Google Play Store"

    class SortOrder(models.TextChoices):
        NEWEST = "NEWEST", "Newest"
        RELEVANT = "RELEVANT", "Relevant"

    class QuotaSource(models.TextChoices):
        FREE = "FREE", "Free Trial"
        CREDIT = "CREDIT", "Credit"
        SUBSCRIPTION = "SUBSCRIPTION", "Subscription"
        ADMIN = "ADMIN", "Admin Unlimited"

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        CRAWLING = "CRAWLING", "Crawling"
        PREPROCESSING = "PREPROCESSING", "Preprocessing"
        LABELING = "LABELING", "Labeling"
        GENERATING_ASSETS = "GENERATING_ASSETS", "Generating Assets"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="analysis_jobs",
    )
    platform = models.CharField(max_length=20, choices=Platform.choices)
    source_url = models.URLField(max_length=500)
    source_id = models.CharField(max_length=255)
    source_title = models.CharField(max_length=500, blank=True, default="")
    sort_order = models.CharField(
        max_length=20,
        choices=SortOrder.choices,
        default=SortOrder.NEWEST,
    )
    quota_source = models.CharField(max_length=20, choices=QuotaSource.choices)
    max_comments = models.PositiveIntegerField()

    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
    )
    progress_percent = models.PositiveSmallIntegerField(default=0)

    raw_count = models.PositiveIntegerField(default=0)
    duplicate_removed_count = models.PositiveIntegerField(default=0)
    empty_removed_count = models.PositiveIntegerField(default=0)
    clean_count = models.PositiveIntegerField(default=0)

    sentiment_summary = models.JSONField(null=True, blank=True)
    avg_confidence = models.FloatField(null=True, blank=True)
    bab4_summary = models.TextField(blank=True, default="")

    raw_csv_path = models.CharField(max_length=500, blank=True, default="")
    clean_csv_path = models.CharField(max_length=500, null=True, blank=True)
    labeled_csv_path = models.CharField(max_length=500, null=True, blank=True)
    chart_dist_png_path = models.CharField(max_length=500, null=True, blank=True)
    wordcloud_png_path = models.CharField(max_length=500, null=True, blank=True)
    wordcloud_pos_png_path = models.CharField(max_length=500, null=True, blank=True)
    wordcloud_neg_png_path = models.CharField(max_length=500, null=True, blank=True)

    assets_expired_at = models.DateTimeField(null=True, blank=True, db_index=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.platform}:{self.source_id} ({self.status})"
