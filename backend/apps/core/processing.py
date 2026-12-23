"""Lease-based lifecycle operations for ``ProcessingRun`` subclasses.

Every state transition is a single conditional UPDATE (or a row lock inside a short
transaction), so concurrent or duplicated workers cannot both own a run:

* ``claim`` moves QUEUED -> RUNNING and issues a fresh ``attempt_token``.
* ``heartbeat``/``fail``/``lock_for_publish`` only succeed for the current token holder.
* ``schedule_retry`` returns the run to QUEUED with a backoff, bounded by max attempts.
* ``recover`` handles runs whose worker vanished (stale heartbeat) or whose dispatch was lost.

Expensive work (parsing, NLP) happens between these calls, never inside a transaction.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, QuerySet
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.models import ProcessingRun, ProcessingStatus

logger = logging.getLogger(__name__)

INTERRUPTED_ERROR_CODE = "INTERRUPTED"


class LeaseLost(Exception):
    """The run was deleted, reclaimed, or finished by someone else; stop working on it."""


@dataclass(frozen=True, slots=True)
class Lease:
    run_id: uuid.UUID
    token: uuid.UUID
    attempt: int


def claim[R: ProcessingRun](model: type[R], run_id: uuid.UUID) -> Lease | None:
    token = uuid.uuid4()
    now = timezone.now()
    updated = model._default_manager.filter(pk=run_id, status=ProcessingStatus.QUEUED).update(
        status=ProcessingStatus.RUNNING,
        attempt_token=token,
        attempt_count=F("attempt_count") + 1,
        started_at=Coalesce(F("started_at"), now),
        heartbeat_at=now,
        completed_at=None,
        progress=0,
        current_stage="",
    )
    if not updated:
        return None
    attempt = model._default_manager.values_list("attempt_count", flat=True).get(pk=run_id)
    return Lease(run_id=run_id, token=token, attempt=attempt)


def _owned[R: ProcessingRun](model: type[R], lease: Lease) -> QuerySet[R]:
    return model._default_manager.filter(
        pk=lease.run_id, status=ProcessingStatus.RUNNING, attempt_token=lease.token
    )


def heartbeat[R: ProcessingRun](model: type[R], lease: Lease, *, stage: str, progress: int) -> None:
    updated = _owned(model, lease).update(
        current_stage=stage, progress=max(0, min(progress, 100)), heartbeat_at=timezone.now()
    )
    if not updated:
        raise LeaseLost(f"{model.__name__} {lease.run_id} is no longer owned by this worker.")


def fail[R: ProcessingRun](model: type[R], lease: Lease, *, code: str, message: str) -> bool:
    return bool(
        _owned(model, lease).update(
            status=ProcessingStatus.FAILED,
            error_code=code,
            error_message=message[:4000],
            completed_at=timezone.now(),
            attempt_token=None,
        )
    )


def lock_for_publish[R: ProcessingRun](model: type[R], lease: Lease) -> R:
    """Lock the run row; must be called inside ``transaction.atomic()``."""
    run = _owned(model, lease).select_for_update().first()
    if run is None:
        raise LeaseLost(f"{model.__name__} {lease.run_id} cannot be published by this worker.")
    return run


def mark_succeeded(run: ProcessingRun, *, extra_fields: list[str]) -> None:
    run.status = ProcessingStatus.SUCCEEDED
    run.progress = 100
    run.current_stage = "completed"
    run.completed_at = timezone.now()
    run.attempt_token = None
    run.error_code = ""
    run.error_message = ""
    run.save(
        update_fields=[
            "status",
            "progress",
            "current_stage",
            "completed_at",
            "attempt_token",
            "error_code",
            "error_message",
            "updated_at",
            *extra_fields,
        ]
    )


def retry_delay(attempt: int) -> timedelta:
    base = settings.PROCESSING_RETRY_BASE_DELAY_SECONDS
    return timedelta(seconds=base * (2 ** max(attempt - 1, 0)))


def schedule_retry[R: ProcessingRun](
    model: type[R],
    lease: Lease,
    *,
    code: str,
    message: str,
    redispatch: Callable[[R, timedelta], None],
) -> bool:
    """Return the run to QUEUED for another attempt, or fail it when attempts are exhausted.

    Returns True when a retry was scheduled.
    """
    with transaction.atomic():
        run = _owned(model, lease).select_for_update().first()
        if run is None:
            return False
        run.error_code = code
        run.error_message = message[:4000]
        run.attempt_token = None
        if run.attempt_count >= settings.PROCESSING_MAX_ATTEMPTS:
            run.status = ProcessingStatus.FAILED
            run.completed_at = timezone.now()
            run.save()
            return False
        run.status = ProcessingStatus.QUEUED
        run.queued_at = timezone.now()
        run.save()
        redispatch(run, retry_delay(run.attempt_count))
        return True


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    requeued: int
    failed: int
    redispatched: int


def recover[R: ProcessingRun](
    model: type[R], *, redispatch: Callable[[R, timedelta], None]
) -> RecoveryReport:
    now = timezone.now()
    stale_before = now - timedelta(seconds=settings.PROCESSING_STALE_AFTER_SECONDS)
    redispatch_before = now - timedelta(seconds=settings.PROCESSING_REDISPATCH_AFTER_SECONDS)
    requeued = failed = redispatched = 0

    with transaction.atomic():
        stale = model._default_manager.select_for_update(skip_locked=True).filter(
            status=ProcessingStatus.RUNNING, heartbeat_at__lt=stale_before
        )
        for run in stale:
            run.attempt_token = None
            run.error_code = INTERRUPTED_ERROR_CODE
            run.error_message = "The worker stopped reporting progress."
            if run.attempt_count >= settings.PROCESSING_MAX_ATTEMPTS:
                run.status = ProcessingStatus.FAILED
                run.completed_at = now
                failed += 1
            else:
                run.status = ProcessingStatus.QUEUED
                run.queued_at = now
                redispatch(run, timedelta(0))
                requeued += 1
            run.save()

        lost = model._default_manager.select_for_update(skip_locked=True).filter(
            status=ProcessingStatus.QUEUED, queued_at__lt=redispatch_before
        )
        for run in lost:
            run.queued_at = now
            run.save(update_fields=["queued_at", "updated_at"])
            redispatch(run, timedelta(0))
            redispatched += 1

    if requeued or failed or redispatched:
        logger.warning(
            "Recovered interrupted processing runs.",
            extra={
                "model": model.__name__,
                "requeued": requeued,
                "failed": failed,
                "redispatched": redispatched,
            },
        )
    return RecoveryReport(requeued=requeued, failed=failed, redispatched=redispatched)
