import uuid

from django.db import models
from django.utils import timezone


class ProcessingStatus(models.TextChoices):
    QUEUED = "QUEUED", "Queued"
    RUNNING = "RUNNING", "Running"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    FAILED = "FAILED", "Failed"


ACTIVE_STATUSES = (ProcessingStatus.QUEUED, ProcessingStatus.RUNNING)


class ProcessingRun(models.Model):
    """Shared state machine for asynchronously processed runs (ingestion and analysis).

    The application database is the source of truth for processing status. A worker may only
    mutate a RUNNING run while holding its current ``attempt_token`` (see ``apps.core.processing``),
    which prevents stale or duplicate workers from overwriting newer state.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    status = models.CharField(
        max_length=16, choices=ProcessingStatus.choices, default=ProcessingStatus.QUEUED
    )
    current_stage = models.CharField(max_length=64, blank=True, default="")
    progress = models.PositiveSmallIntegerField(default=0)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    attempt_token = models.UUIDField(null=True, blank=True, editable=False)
    queued_at = models.DateTimeField(default=timezone.now)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=models.Q(progress__lte=100),
                name="%(app_label)s_%(class)s_progress_range",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=ProcessingStatus.RUNNING)
                | models.Q(attempt_token__isnull=False),
                name="%(app_label)s_%(class)s_running_has_token",
            ),
        ]

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.completed_at is None:
            return None
        return (self.completed_at - self.started_at).total_seconds()
