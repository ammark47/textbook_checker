import uuid

import factory

from apps.analyses.models import (
    AnalysisRun,
    Concept,
    ConceptDependency,
    DependencyStatus,
    ExplanationStatus,
    Finding,
    RelationType,
    Severity,
)
from apps.core.models import ProcessingStatus
from apps.documents.tests.factories import SucceededIngestionRunFactory
from engine.analysis import ENGINE_VERSION


class AnalysisRunFactory(factory.django.DjangoModelFactory[AnalysisRun]):
    class Meta:
        model = AnalysisRun

    ingestion_run = factory.SubFactory(SucceededIngestionRunFactory)
    document = factory.SelfAttribute("ingestion_run.document")
    engine_version = ENGINE_VERSION
    nlp_model_version = "test-model"
    configuration = factory.LazyFunction(dict)
    configuration_fingerprint = factory.LazyFunction(lambda: uuid.uuid4().hex)
    status = ProcessingStatus.QUEUED


class SucceededAnalysisRunFactory(AnalysisRunFactory):
    status = ProcessingStatus.SUCCEEDED
    progress = 100


class ConceptFactory(factory.django.DjangoModelFactory[Concept]):
    class Meta:
        model = Concept

    analysis_run = factory.SubFactory(SucceededAnalysisRunFactory)
    ingestion_run = factory.SelfAttribute("analysis_run.ingestion_run")
    canonical_name = factory.Sequence(lambda n: f"concept {n}")
    normalized_name = factory.SelfAttribute("canonical_name")
    significance_score = 1.0
    occurrence_count = 3
    explanation_status = ExplanationStatus.DEFINED


class DependencyFactory(factory.django.DjangoModelFactory[ConceptDependency]):
    class Meta:
        model = ConceptDependency

    analysis_run = factory.SelfAttribute("prerequisite_concept.analysis_run")
    prerequisite_concept = factory.SubFactory(ConceptFactory)
    dependent_concept = factory.SubFactory(
        ConceptFactory, analysis_run=factory.SelfAttribute("..prerequisite_concept.analysis_run")
    )
    relation_type = RelationType.PREREQUISITE
    status = DependencyStatus.CANDIDATE
    detection_method = "test"
    evidence_score = 0.5


class FindingFactory(factory.django.DjangoModelFactory[Finding]):
    class Meta:
        model = Finding

    analysis_run = factory.SubFactory(SucceededAnalysisRunFactory)
    ingestion_run = factory.SelfAttribute("analysis_run.ingestion_run")
    rule_identifier = "MISSING_EXPLANATION"
    rule_version = "1.0"
    finding_type = factory.SelfAttribute("rule_identifier")
    severity = Severity.MEDIUM
    evidence_score = 0.5
    title = factory.Sequence(lambda n: f"Finding {n}")
    description = "Synthetic finding."
    dedup_key = factory.Sequence(lambda n: f"key-{n}")
