from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestionConfiguration:
    """Limits and layout heuristics for ingestion. Persisted with each ingestion run."""

    max_pages: int = 1500
    max_uncompressed_bytes: int = 400 * 1024 * 1024
    max_compression_ratio: int = 100
    max_archive_entries: int = 5000

    # A document whose substantive text is below this many characters per page is treated as
    # image-only (when it contains images) or empty.
    min_characters_per_page: int = 40
    min_total_characters: int = 200

    # Lines in the top/bottom band of a page that repeat on at least this many distinct pages
    # are classified as running headers/footers. Chapter headers repeat inside one chapter, so
    # the threshold is a page count rather than a fraction of the whole book.
    page_band_fraction: float = 0.08
    artifact_min_pages: int = 3
    artifact_min_page_fraction: float = 0.25

    heading_max_words: int = 16
    heading_font_ratio: float = 1.15
    max_heading_levels: int = 4

    # Fallback segmentation when no structure can be identified.
    synthetic_section_words: int = 1500

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
