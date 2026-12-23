import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.analyses import selectors, services
from apps.analyses.graph import GraphQuery, build_graph
from apps.analyses.models import AnalysisRun
from apps.core.models import ProcessingStatus
from apps.documents import services as document_services
from apps.documents.models import IngestionRun
from engine.analysis import ENGINE_VERSION
from engine.analysis.annotation import load_pipeline, model_version
from engine.benchmark import describe
from engine.ingestion import PARSER_VERSION

_PAGE = 50


class Command(BaseCommand):
    help = (
        "Benchmark the full stack on a real file: upload, ingestion and analysis including "
        "PostgreSQL persistence, then the result queries behind the read endpoints. Use "
        "`python -m engine benchmark` for engine-only timings and Python-heap memory."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("path", type=Path)
        parser.add_argument("--user", required=True, help="Owner of the benchmark documents.")
        parser.add_argument("--repeat", type=int, default=3)
        parser.add_argument(
            "--keep", action="store_true", help="Keep the documents created by the benchmark."
        )
        parser.add_argument("--output", type=Path, help="Also write the JSON report here.")

    def handle(self, *args: Any, **options: Any) -> None:
        path: Path = options["path"]
        if not path.is_file():
            raise CommandError(f"File not found: {path}")
        user_model = get_user_model()
        try:
            owner = user_model._default_manager.get_by_natural_key(options["user"])
        except user_model.DoesNotExist as exc:
            raise CommandError(f"Unknown user {options['user']!r}.") from exc

        load_started = time.perf_counter()
        load_pipeline()
        model_load_seconds = time.perf_counter() - load_started

        samples: dict[str, list[float]] = {}
        queries: dict[str, int] = {}
        counts: dict[str, Any] = {}
        for _ in range(max(options["repeat"], 1)):
            sample, queries, counts = self._run_once(path, owner, keep=options["keep"])
            for key, seconds in sample.items():
                samples.setdefault(key, []).append(seconds)

        report = {
            "file": path.name,
            "bytes": path.stat().st_size,
            "engine_version": ENGINE_VERSION,
            "parser_version": PARSER_VERSION,
            "model_version": model_version(),
            "repeat": max(options["repeat"], 1),
            "document": counts,
            "model_load_seconds": round(model_load_seconds, 3),
            "seconds": {key: describe(values) for key, values in samples.items()},
            "queries_per_read": queries,
        }
        text = json.dumps(report, indent=2)
        if options["output"]:
            options["output"].parent.mkdir(parents=True, exist_ok=True)
            options["output"].write_text(text + "\n", encoding="utf-8")
        self.stdout.write(text)

    def _run_once(
        self, path: Path, owner: Any, *, keep: bool
    ) -> tuple[dict[str, float], dict[str, int], dict[str, Any]]:
        seconds: dict[str, float] = {}

        def timed[T](key: str, action: Callable[[], T]) -> T:
            started = time.perf_counter()
            result = action()
            seconds[key] = time.perf_counter() - started
            return result

        with path.open("rb") as source:
            document, ingestion = timed(
                "upload",
                lambda: document_services.upload_document(
                    owner=owner, uploaded_file=File(source, name=path.name), enqueue=False
                ),
            )
        try:
            timed("ingestion", lambda: document_services.run_ingestion(ingestion.pk))
            ingestion = IngestionRun.objects.get(pk=ingestion.pk)
            if ingestion.status != ProcessingStatus.SUCCEEDED:
                raise CommandError(f"Ingestion failed: {ingestion.error_code}")
            run, _ = services.request_analysis(document=document, force=True, enqueue=False)
            timed("analysis", lambda: services.run_analysis(run.pk))
            run = AnalysisRun.objects.get(pk=run.pk)
            if run.status != ProcessingStatus.SUCCEEDED:
                raise CommandError(f"Analysis failed: {run.error_code}: {run.error_message}")
            queries = self._time_reads(run, seconds)
            counts = {
                "pages": ingestion.page_count,
                "words": ingestion.word_count,
                "sections": ingestion.section_count,
                "concepts": run.summary_statistics.get("concepts"),
                "occurrences": run.summary_statistics.get("occurrences"),
                "findings": run.summary_statistics.get("findings"),
            }
        finally:
            if not keep:
                document_services.delete_document(document=document)
        return seconds, queries, counts

    def _time_reads(self, run: AnalysisRun, seconds: dict[str, float]) -> dict[str, int]:
        """Evaluate the querysets behind the first page of each read endpoint."""
        reads: dict[str, Callable[[], object]] = {
            "read_findings": lambda: list(selectors.findings_of(run)[:_PAGE]),
            "read_concepts": lambda: list(selectors.concepts_of(run)[:_PAGE]),
            "read_sections": lambda: list(selectors.section_scores_of(run)[:_PAGE]),
            "read_graph": lambda: build_graph(run, GraphQuery(depth=2)),
        }
        queries: dict[str, int] = {}
        for key, read in reads.items():
            with CaptureQueriesContext(connection) as captured:
                started = time.perf_counter()
                read()
                seconds[key] = time.perf_counter() - started
            queries[key] = len(captured)
        return queries
