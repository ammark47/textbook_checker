from collections.abc import Callable
from typing import IO, Protocol

from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.schemas import DocumentFormat, ParsedDocument

ProgressCallback = Callable[[str, int], None]
"""Called with (stage, percent). May raise to abort processing (e.g. a lost worker lease)."""


class DocumentParser(Protocol):
    format: DocumentFormat

    def parse(
        self,
        stream: IO[bytes],
        config: IngestionConfiguration,
        progress: ProgressCallback | None = None,
    ) -> ParsedDocument: ...
