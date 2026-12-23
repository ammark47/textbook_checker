from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.core import processing
from apps.core.models import ProcessingStatus
from apps.documents.models import IngestionRun
from apps.documents.tests.factories import IngestionRunFactory

pytestmark = pytest.mark.django_db


def test_claim_transitions_queued_run_and_rejects_duplicate_delivery() -> None:
    run = IngestionRunFactory()

    lease = processing.claim(IngestionRun, run.pk)
    duplicate = processing.claim(IngestionRun, run.pk)

    assert lease is not None
    assert lease.attempt == 1
    assert duplicate is None
    run.refresh_from_db()
    assert run.status == ProcessingStatus.RUNNING
    assert run.attempt_token == lease.token
    assert run.started_at is not None


def test_heartbeat_with_stale_token_raises_lease_lost() -> None:
    run = IngestionRunFactory()
    lease = processing.claim(IngestionRun, run.pk)
    assert lease is not None
    stale = processing.Lease(run_id=run.pk, token=run.pk, attempt=1)

    processing.heartbeat(IngestionRun, lease, stage="parsing", progress=40)
    with pytest.raises(processing.LeaseLost):
        processing.heartbeat(IngestionRun, stale, stage="parsing", progress=50)

    run.refresh_from_db()
    assert (run.current_stage, run.progress) == ("parsing", 40)


def test_heartbeat_after_deletion_raises_lease_lost() -> None:
    run = IngestionRunFactory()
    lease = processing.claim(IngestionRun, run.pk)
    assert lease is not None
    run.document.delete()

    with pytest.raises(processing.LeaseLost):
        processing.heartbeat(IngestionRun, lease, stage="parsing", progress=10)


@override_settings(PROCESSING_MAX_ATTEMPTS=2)
def test_schedule_retry_is_bounded_by_max_attempts() -> None:
    run = IngestionRunFactory()
    redispatched: list[timedelta] = []

    def redispatch(_run: IngestionRun, delay: timedelta) -> None:
        redispatched.append(delay)

    first = processing.claim(IngestionRun, run.pk)
    assert first is not None
    assert processing.schedule_retry(
        IngestionRun, first, code="TRANSIENT", message="db hiccup", redispatch=redispatch
    )
    run.refresh_from_db()
    assert run.status == ProcessingStatus.QUEUED

    second = processing.claim(IngestionRun, run.pk)
    assert second is not None
    assert not processing.schedule_retry(
        IngestionRun, second, code="TRANSIENT", message="db hiccup", redispatch=redispatch
    )
    final = IngestionRun.objects.get(pk=run.pk)
    assert final.status == ProcessingStatus.FAILED
    assert final.error_code == "TRANSIENT"
    assert len(redispatched) == 1


def test_fail_only_applies_to_current_lease_holder() -> None:
    run = IngestionRunFactory()
    lease = processing.claim(IngestionRun, run.pk)
    assert lease is not None
    stale = processing.Lease(run_id=run.pk, token=run.pk, attempt=1)

    assert not processing.fail(IngestionRun, stale, code="INTERNAL", message="x")
    assert processing.fail(IngestionRun, lease, code="MALFORMED", message="bad xref")

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.attempt_token is None


@override_settings(PROCESSING_STALE_AFTER_SECONDS=60, PROCESSING_REDISPATCH_AFTER_SECONDS=60)
def test_recover_requeues_stale_running_and_redispatches_lost_queued_runs() -> None:
    stale_run = IngestionRunFactory()
    assert processing.claim(IngestionRun, stale_run.pk) is not None
    long_ago = timezone.now() - timedelta(hours=1)
    IngestionRun.objects.filter(pk=stale_run.pk).update(heartbeat_at=long_ago)
    lost_run = IngestionRunFactory(queued_at=long_ago)
    fresh_run = IngestionRunFactory()
    redispatched: list[IngestionRun] = []

    report = processing.recover(
        IngestionRun, redispatch=lambda run, _delay: redispatched.append(run)
    )

    assert report == processing.RecoveryReport(requeued=1, failed=0, redispatched=1)
    assert {run.pk for run in redispatched} == {stale_run.pk, lost_run.pk}
    assert fresh_run.pk not in {run.pk for run in redispatched}
    stale_run.refresh_from_db()
    assert stale_run.status == ProcessingStatus.QUEUED
    assert stale_run.error_code == processing.INTERRUPTED_ERROR_CODE
