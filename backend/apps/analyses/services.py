"""Analysis request, execution, publication, and finding review use cases."""

import logging
import uuid
from collections import Counter
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.db import IntegrityError, InterfaceError, OperationalError, transaction
from django.utils import timezone

from apps.analyses import tasks
from apps.analyses.exceptions import InvalidAnalysisConfiguration
from apps.analyses.loading import StoredDocument, load_stored_document
from apps.analyses.models import (
    AnalysisErrorCode,
    AnalysisRun,
    Concept,
    ConceptDependency,
    ConceptOccurrence,
    Finding,
    ReviewStatus,
    SectionScore,
)
from apps.core import processing
from apps.core.dispatch import dispatch
from apps.core.exceptions import ResourceNotFound, ServiceUnavailable
from apps.core.models import ACTIVE_STATUSES, ProcessingStatus
from apps.documents import selectors as document_selectors
from apps.documents.exceptions import IngestionNotReady
from apps.documents.models import Document, IngestionRun
from engine.analysis import ENGINE_VERSION
from engine.analysis.annotation import ModelNotInstalledError, model_version
from engine.analysis.configuration import AnalysisConfiguration, ConfigurationError
from engine.analysis.schemas import AnalysisResult, RelationType

logger = logging.getLogger(__name__)

_TRANSIENT_ERRORS = (OperationalError, InterfaceError)


def _enqueue_analysis(run: AnalysisRun, delay: timedelta | None = None) -> None:
    run_after = timezone.now() + delay if delay else None
    dispatch(tasks.analyze_document_task, run_after=run_after, analysis_run_id=str(run.pk))


# ---------------------------------------------------------------- requesting


def parse_configuration(data: Mapping[str, Any] | None) -> AnalysisConfiguration:
    try:
        return AnalysisConfiguration.from_dict(data)
    except ConfigurationError as exc:
        raise InvalidAnalysisConfiguration(
            "The analysis configuration is invalid.", details=exc.errors
        ) from exc


def _resolve_ingestion(document: Document, ingestion_run_id: uuid.UUID | None) -> IngestionRun:
    if ingestion_run_id is None:
        latest = document_selectors.latest_successful_ingestion(document)
        if latest is None:
            raise IngestionNotReady(
                "The document has no successful ingestion run yet.",
                details={"document_id": str(document.pk)},
            )
        return latest
    run = IngestionRun.objects.filter(pk=ingestion_run_id, document=document).first()
    if run is None:
        raise ResourceNotFound("Ingestion run not found for this document.")
    if run.status != ProcessingStatus.SUCCEEDED:
        raise IngestionNotReady(
            f"Ingestion run is {run.status}; only successful runs can be analyzed.",
            details={"status": run.status},
        )
    return run


def request_analysis(
    *,
    document: Document,
    ingestion_run_id: uuid.UUID | None = None,
    configuration: Mapping[str, Any] | None = None,
    force: bool = False,
    enqueue: bool = True,
) -> tuple[AnalysisRun, bool]:
    """Queue an analysis, reusing identical work where possible.

    Returns ``(run, created)``. Unless ``force`` is set, a successful run with the same cache
    key (ingestion run, engine version, NLP model version, configuration fingerprint) is
    returned as is. An identical queued or running analysis is always returned instead of
    starting a duplicate, even with ``force``.
    """
    config = parse_configuration(configuration)
    ingestion = _resolve_ingestion(document, ingestion_run_id)
    try:
        nlp_model_version = model_version()
    except ModelNotInstalledError as exc:
        raise ServiceUnavailable(str(exc), code="nlp_model_unavailable") from exc
    key = {
        "ingestion_run": ingestion,
        "engine_version": ENGINE_VERSION,
        "nlp_model_version": nlp_model_version,
        "configuration_fingerprint": config.fingerprint(),
    }
    if not force:
        cached = (
            AnalysisRun.objects.filter(**key, status=ProcessingStatus.SUCCEEDED)
            .order_by("-completed_at", "-id")
            .first()
        )
        if cached is not None:
            return cached, False
    active = AnalysisRun.objects.filter(**key, status__in=ACTIVE_STATUSES).first()
    if active is not None:
        return active, False
    try:
        with transaction.atomic():
            run = AnalysisRun.objects.create(
                document=document, configuration=config.to_dict(), **key
            )
            if enqueue:
                _enqueue_analysis(run)
    except IntegrityError:
        # A concurrent request created the active run first (partial unique constraint).
        return AnalysisRun.objects.get(**key, status__in=ACTIVE_STATUSES), False
    logger.info(
        "Analysis queued.",
        extra={"analysis_run_id": str(run.pk), "ingestion_run_id": str(ingestion.pk)},
    )
    return run, True


# ---------------------------------------------------------------- execution


def run_analysis(analysis_run_id: uuid.UUID) -> None:
    """Execute an analysis run. Idempotent: duplicate or late deliveries are no-ops."""
    lease = processing.claim(AnalysisRun, analysis_run_id)
    if lease is None:
        logger.info(
            "Analysis run not claimable (already processed, running, or deleted).",
            extra={"analysis_run_id": str(analysis_run_id)},
        )
        return
    log_context = {"analysis_run_id": str(analysis_run_id), "attempt": lease.attempt}
    logger.info("Analysis started.", extra=log_context)

    def report(stage: str, percent: int) -> None:
        # Loading takes 0-10%, the engine 10-90%, and persistence the remainder.
        processing.heartbeat(AnalysisRun, lease, stage=stage, progress=10 + percent * 8 // 10)

    try:
        from engine.analysis.pipeline import analyze  # noqa: PLC0415 - heavy NLP imports

        run = AnalysisRun.objects.select_related("ingestion_run__document").get(pk=analysis_run_id)
        _check_versions(run)
        processing.heartbeat(AnalysisRun, lease, stage="loading", progress=2)
        stored = load_stored_document(run.ingestion_run)
        config = AnalysisConfiguration.from_dict(run.configuration)
        result = analyze(stored.document, config, progress=report)
        processing.heartbeat(AnalysisRun, lease, stage="persisting", progress=92)
        _publish(lease, stored, result)
    except processing.LeaseLost:
        logger.info("Analysis abandoned: run deleted or reclaimed.", extra=log_context)
    except AnalysisRun.DoesNotExist:
        logger.info("Analysis abandoned: run deleted.", extra=log_context)
    except _VersionMismatch as exc:
        processing.fail(
            AnalysisRun, lease, code=AnalysisErrorCode.VERSION_MISMATCH, message=str(exc)
        )
        logger.error("Analysis versions changed since it was queued.", extra=log_context)
    except ModelNotInstalledError as exc:
        processing.fail(
            AnalysisRun, lease, code=AnalysisErrorCode.MODEL_UNAVAILABLE, message=str(exc)
        )
        logger.error("NLP model is not installed.", extra=log_context)
    except _TRANSIENT_ERRORS as exc:
        retried = processing.schedule_retry(
            AnalysisRun,
            lease,
            code=AnalysisErrorCode.TRANSIENT,
            message=f"{type(exc).__name__}: {exc}",
            redispatch=_enqueue_analysis,
        )
        logger.warning("Transient analysis failure.", extra={**log_context, "retried": retried})
    except Exception as exc:
        processing.fail(
            AnalysisRun,
            lease,
            code=AnalysisErrorCode.INTERNAL,
            message=f"Unexpected error: {type(exc).__name__}",
        )
        logger.exception("Analysis failed unexpectedly.", extra=log_context)
        raise
    else:
        logger.info(
            "Analysis succeeded.",
            extra={
                **log_context,
                "concepts": len(result.concepts),
                "findings": len(result.findings),
            },
        )


class _VersionMismatch(Exception):
    pass


def _check_versions(run: AnalysisRun) -> None:
    """Results must match the versions recorded in the cache key they are stored under."""
    current = (ENGINE_VERSION, model_version())
    recorded = (run.engine_version, run.nlp_model_version)
    if current != recorded:
        raise _VersionMismatch(
            f"Queued for engine/model {recorded}, but this worker runs {current}. "
            "Request the analysis again."
        )


# ---------------------------------------------------------------- publication


def _publish(lease: processing.Lease, stored: StoredDocument, result: AnalysisResult) -> None:
    """Persist all results atomically, only if this worker still owns the run."""
    batch_size = settings.PERSISTENCE_BATCH_SIZE
    section_ids = stored.section_ids
    block_ids = stored.block_ids
    occurrences = result.occurrences

    def block_of(occurrence_index: int | None) -> uuid.UUID | None:
        if occurrence_index is None:
            return None
        return block_ids[occurrences[occurrence_index].block_position]

    with transaction.atomic():
        run = processing.lock_for_publish(AnalysisRun, lease)
        common = {"analysis_run_id": run.pk}
        with_ingestion = {**common, "ingestion_run_id": run.ingestion_run_id}

        concept_ids = [uuid.uuid7() for _ in result.concepts]
        types_by_concept: dict[int, Counter[str]] = {}
        for occurrence in occurrences:
            types_by_concept.setdefault(occurrence.concept, Counter())[
                occurrence.occurrence_type.value
            ] += 1
        Concept.objects.bulk_create(
            (
                Concept(
                    id=concept_ids[c.index],
                    **with_ingestion,
                    canonical_name=c.canonical_name[:255],
                    normalized_name=c.normalized_name[:255],
                    aliases=[alias[:255] for alias in c.aliases],
                    significance_score=c.significance,
                    occurrence_count=c.occurrence_count,
                    explanation_status=c.explanation_status.value,
                    uses_before_explanation=c.uses_before_explanation,
                    attributed_burden=c.attributed_burden,
                    first_occurrence_block_id=block_of(c.first_occurrence),
                    first_explanation_block_id=block_of(c.first_explanation),
                    key_section_id=(
                        section_ids[c.key_section] if c.key_section is not None else None
                    ),
                    statistics={
                        **dict(c.statistics),
                        "sources": sorted(c.sources),
                        "related_count": c.related_count,
                        "occurrences_by_type": dict(
                            sorted(types_by_concept.get(c.index, Counter()).items())
                        ),
                        "frequency_by_section": {
                            str(section_ids[section]): count
                            for section, count in c.frequency_by_section.items()
                        },
                    },
                )
                for c in result.concepts
            ),
            batch_size=batch_size,
        )
        ConceptOccurrence.objects.bulk_create(
            (
                ConceptOccurrence(
                    **with_ingestion,
                    concept_id=concept_ids[o.concept],
                    text_block_id=block_ids[o.block_position],
                    start_offset=o.start,
                    end_offset=o.end,
                    occurrence_type=o.occurrence_type.value,
                    detection_method=o.detection_method,
                    evidence_score=o.evidence_score,
                )
                for o in occurrences
            ),
            batch_size=batch_size,
        )
        ConceptDependency.objects.bulk_create(
            (
                ConceptDependency(
                    **common,
                    prerequisite_concept_id=first,
                    dependent_concept_id=second,
                    relation_type=d.relation_type.value,
                    status=d.status.value,
                    detection_method=d.detection_method,
                    evidence_score=d.evidence_score,
                    supporting_evidence=_with_ids(d.evidence, stored),
                )
                for d in result.dependencies
                for first, second in [
                    _edge(concept_ids[d.prerequisite], concept_ids[d.dependent], d.relation_type)
                ]
            ),
            batch_size=batch_size,
        )
        SectionScore.objects.bulk_create(
            (
                SectionScore(
                    **with_ingestion,
                    section_id=section_ids[s.section_index],
                    comprehension_burden_score=s.score,
                    burden_share=s.share,
                    rank=s.rank,
                    component_scores=dict(s.components),
                    contributing_factors=[dict(item) for item in s.contributing_factors],
                )
                for s in result.section_scores
            ),
            batch_size=batch_size,
        )
        Finding.objects.bulk_create(
            (
                Finding(
                    **with_ingestion,
                    rule_identifier=f.rule,
                    rule_version=f.rule_version,
                    finding_type=f.rule,
                    severity=f.severity.value,
                    evidence_score=f.evidence_score,
                    title=f.title[:300],
                    description=f.description,
                    primary_section_id=(
                        section_ids[f.section_index] if f.section_index is not None else None
                    ),
                    primary_text_block_id=(
                        block_ids[f.block_position] if f.block_position is not None else None
                    ),
                    concept_id=concept_ids[f.concept] if f.concept is not None else None,
                    dedup_key=f.dedup_key[:128],
                    supporting_evidence={
                        "items": [_with_ids(e.to_dict(), stored) for e in f.evidence]
                    },
                )
                for f in result.findings
            ),
            batch_size=batch_size,
        )
        run.summary_statistics = _summary(result)
        processing.mark_succeeded(run, extra_fields=["summary_statistics"])


def _edge(
    prerequisite: uuid.UUID, dependent: uuid.UUID, relation_type: RelationType
) -> tuple[uuid.UUID, uuid.UUID]:
    # Symmetric RELATED edges are stored once, with the lower UUID first.
    if relation_type == RelationType.RELATED and dependent < prerequisite:
        return dependent, prerequisite
    return prerequisite, dependent


def _with_ids(value: Any, stored: StoredDocument) -> Any:
    """Replace engine block positions and section indices, at any depth, with database
    identifiers. Evidence only ever points at text; it never copies it."""
    if isinstance(value, Mapping):
        data: dict[str, Any] = {}
        for key, item in value.items():
            if key == "block_position":
                data["text_block_id"] = str(stored.block_ids[item]) if item is not None else None
            elif key == "section_index":
                data["section_id"] = str(stored.section_ids[item]) if item is not None else None
            else:
                data[key] = _with_ids(item, stored)
        return data
    if isinstance(value, list | tuple):
        return [_with_ids(item, stored) for item in value]
    return value


def _summary(result: AnalysisResult) -> dict[str, Any]:
    statistics = dict(result.statistics)
    return {
        **statistics,
        "book_burden_selected": result.book_burden,
        "scoring_method": result.configuration.scoring_method,
        "findings_by_severity": dict(
            sorted(Counter(f.severity.value for f in result.findings).items())
        ),
    }


def recover_analyses() -> processing.RecoveryReport:
    return processing.recover(AnalysisRun, redispatch=_enqueue_analysis)


# ---------------------------------------------------------------- review


def review_finding(
    *,
    finding: Finding,
    reviewer: AbstractBaseUser,
    review_status: ReviewStatus,
    note: str | None = None,
) -> Finding:
    """Confirm, dismiss, or reset (PENDING) an editorial finding."""
    finding.review_status = review_status
    if note is not None:
        finding.review_note = note
    if review_status == ReviewStatus.PENDING:
        finding.reviewed_by = None
        finding.reviewed_at = None
        if note is None:
            finding.review_note = ""
    else:
        finding.reviewed_by_id = reviewer.pk
        finding.reviewed_at = timezone.now()
    finding.save(
        update_fields=["review_status", "review_note", "reviewed_by", "reviewed_at", "updated_at"]
    )
    return finding
