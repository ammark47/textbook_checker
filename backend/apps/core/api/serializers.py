from typing import Any

from rest_framework import serializers

# Lifecycle fields shared by ingestion and analysis runs. ``attempt_token`` is internal.
PROCESSING_RUN_FIELDS = (
    "id",
    "status",
    "current_stage",
    "progress",
    "attempt_count",
    "error_code",
    "error_message",
    "queued_at",
    "started_at",
    "completed_at",
    "duration_seconds",
    "created_at",
    "updated_at",
)


class ProcessingRunSerializer(serializers.ModelSerializer[Any]):
    duration_seconds = serializers.FloatField(read_only=True, allow_null=True)
