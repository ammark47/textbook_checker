"""Rebuild the engine's document representation from a persisted ingestion run.

Analysis never re-parses the stored file: it works on the immutable ingestion result, so
offsets in analysis results always refer to the persisted ``TextBlock.normalized_text``.
"""

import uuid
from dataclasses import dataclass

from apps.documents.models import DocumentFormat, IngestionRun, Section, TextBlock
from engine.ingestion.schemas import (
    Block,
    BlockKind,
    ExtractionWarning,
    IngestedDocument,
    SectionNode,
)
from engine.ingestion.schemas import DocumentFormat as EngineFormat
from engine.ingestion.schemas import SectionKind as EngineSectionKind

_FORMATS = {DocumentFormat.PDF: EngineFormat.PDF, DocumentFormat.DOCX: EngineFormat.DOCX}


@dataclass(frozen=True, slots=True)
class StoredDocument:
    """An engine document plus the database identifiers of its sections and blocks."""

    document: IngestedDocument
    section_ids: tuple[uuid.UUID, ...]  # indexed by engine section index (= position)
    block_ids: dict[int, uuid.UUID]  # keyed by engine block position


def load_stored_document(run: IngestionRun) -> StoredDocument:
    sections = list(
        Section.objects.filter(ingestion_run=run)
        .order_by("position")
        .values_list(
            "id",
            "parent_id",
            "heading",
            "section_number",
            "kind",
            "depth",
            "position",
            "start_page",
            "end_page",
            "word_count",
        )
    )
    index_of = {row[0]: row[6] for row in sections}
    nodes = tuple(
        SectionNode(
            index=position,
            parent_index=index_of[parent_id] if parent_id is not None else None,
            heading=heading,
            number=number,
            kind=EngineSectionKind(kind),
            depth=depth,
            start_page=start_page,
            end_page=end_page,
            word_count=word_count,
        )
        for (
            _,
            parent_id,
            heading,
            number,
            kind,
            depth,
            position,
            start_page,
            end_page,
            word_count,
        ) in sections
    )

    blocks: list[Block] = []
    block_ids: dict[int, uuid.UUID] = {}
    rows = (
        TextBlock.objects.filter(ingestion_run=run)
        .order_by("position")
        .values_list(
            "id",
            "section_id",
            "block_type",
            "original_text",
            "normalized_text",
            "page_number",
            "position",
            "source_metadata",
        )
    )
    for block_id, section_id, kind, original, normalized, page, position, meta in rows.iterator(
        chunk_size=2000
    ):
        block_ids[position] = block_id
        blocks.append(
            Block(
                position=position,
                kind=BlockKind(kind),
                section_index=index_of[section_id],
                original_text=original,
                normalized_text=normalized,
                page_number=page,
                offset_map=tuple(tuple(segment) for segment in meta.get("offset_map", [])),
                locator=meta.get("locator", {}),
                style=meta.get("style", {}),
            )
        )

    document = IngestedDocument(
        format=_FORMATS[DocumentFormat(run.document.content_type)],
        parser_version=run.parser_version,
        title=run.document.title,
        language=run.document.detected_language or "en",
        page_count=run.page_count,
        sections=nodes,
        blocks=tuple(blocks),
        warnings=tuple(
            ExtractionWarning(
                code=warning.get("code", ""),
                message=warning.get("message", ""),
                pages=tuple(warning.get("pages", ())),
            )
            for warning in run.extraction_warnings
        ),
        statistics=dict(run.extraction_statistics),
    )
    return StoredDocument(
        document=document,
        section_ids=tuple(row[0] for row in sections),
        block_ids=block_ids,
    )
