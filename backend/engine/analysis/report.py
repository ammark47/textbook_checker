"""JSON-serializable view of an analysis for the CLI (local files only; never logged)."""

from typing import Any

from engine.analysis.schemas import AnalysisResult, Evidence
from engine.ingestion.schemas import IngestedDocument

_SNIPPET_CONTEXT = 60


def _snippet(document: IngestedDocument, evidence: Evidence) -> str | None:
    if evidence.block_position is None or evidence.start is None or evidence.end is None:
        return None
    text = document.blocks[evidence.block_position].normalized_text
    start = max(evidence.start - _SNIPPET_CONTEXT, 0)
    end = min(evidence.end + _SNIPPET_CONTEXT, len(text))
    prefix = "\u2026" if start else ""
    suffix = "\u2026" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"


def result_to_dict(
    result: AnalysisResult, document: IngestedDocument, *, include_snippets: bool = True
) -> dict[str, Any]:
    sections = document.sections

    def section_ref(index: int | None) -> dict[str, Any] | None:
        if index is None:
            return None
        section = sections[index]
        return {"index": index, "number": section.number, "heading": section.heading}

    def evidence_dict(item: Evidence) -> dict[str, Any]:
        data = item.to_dict()
        if include_snippets and (snippet := _snippet(document, item)):
            data["snippet"] = snippet
        return data

    concepts = result.concepts
    return {
        "engine_version": result.engine_version,
        "model_version": result.model_version,
        "configuration": result.configuration.to_dict(),
        "configuration_fingerprint": result.configuration_fingerprint,
        "document": {
            "title": document.title,
            "format": document.format.value,
            "pages": document.page_count,
            "words": document.word_count,
            "sections": len(sections),
            "warnings": [warning.to_dict() for warning in document.warnings],
        },
        "book_burden": result.book_burden,
        "statistics": dict(result.statistics),
        "sections": [
            {
                "section": section_ref(score.section_index),
                "score": score.score,
                "share": score.share,
                "rank": score.rank,
                "components": dict(score.components),
                "contributing_factors": list(score.contributing_factors),
            }
            for score in sorted(result.section_scores, key=lambda s: s.rank)
        ],
        "findings": [
            {
                "rule": finding.rule,
                "rule_version": finding.rule_version,
                "severity": finding.severity.value,
                "evidence_score": finding.evidence_score,
                "title": finding.title,
                "description": finding.description,
                "section": section_ref(finding.section_index),
                "concept": concepts[finding.concept].normalized_name
                if finding.concept is not None
                else None,
                "evidence": [evidence_dict(item) for item in finding.evidence],
            }
            for finding in result.findings
        ],
        "concepts": [
            {
                "name": concept.canonical_name,
                "normalized_name": concept.normalized_name,
                "aliases": list(concept.aliases),
                "explanation_status": concept.explanation_status.value,
                "occurrences": concept.occurrence_count,
                "significance": concept.significance,
                "key_section": section_ref(concept.key_section),
                "uses_before_explanation": concept.uses_before_explanation,
                "attributed_burden": concept.attributed_burden,
                "related_concepts": concept.related_count,
            }
            for concept in sorted(concepts, key=lambda c: (-c.significance, c.normalized_name))
        ],
        "prerequisites": [
            {
                "prerequisite": concepts[edge.prerequisite].normalized_name,
                "dependent": concepts[edge.dependent].normalized_name,
                "status": edge.status.value,
                "method": edge.detection_method,
                "evidence_score": edge.evidence_score,
            }
            for edge in result.dependencies
            if edge.relation_type == "PREREQUISITE"
        ],
    }
