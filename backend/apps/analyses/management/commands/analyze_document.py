import json
from typing import Any
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.analyses import services
from apps.analyses.models import AnalysisRun
from apps.core.exceptions import ApplicationError
from apps.core.models import ProcessingStatus
from apps.documents.models import Document


class Command(BaseCommand):
    help = "Analyze an ingested document (queued, or inline with --now)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("document_id", type=UUID)
        parser.add_argument(
            "--ingestion-run",
            type=UUID,
            help="Ingestion run to analyze (default: the latest successful one).",
        )
        parser.add_argument(
            "--config",
            default="{}",
            help='Analysis configuration as JSON, e.g. \'{"assumed_knowledge": ["force"]}\'.',
        )
        parser.add_argument(
            "--force", action="store_true", help="Re-run even if cached results exist."
        )
        parser.add_argument(
            "--now",
            action="store_true",
            help="Run the analysis in this process instead of queueing it for a worker.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            configuration = json.loads(options["config"])
        except json.JSONDecodeError as exc:
            raise CommandError(f"--config is not valid JSON: {exc}") from exc
        if not isinstance(configuration, dict):
            raise CommandError("--config must be a JSON object.")
        document = Document.objects.filter(pk=options["document_id"]).first()
        if document is None:
            raise CommandError(f"Document {options['document_id']} not found.")

        try:
            run, created = services.request_analysis(
                document=document,
                ingestion_run_id=options["ingestion_run"],
                configuration=configuration,
                force=options["force"],
                enqueue=not options["now"],
            )
        except ApplicationError as exc:
            detail = f" {exc.details}" if exc.details else ""
            raise CommandError(f"{exc.code}: {exc.message}{detail}") from exc

        if not created:
            self.stdout.write(f"Reusing analysis run {run.pk} ({run.status}).")
            return
        self.stdout.write(f"Analysis run {run.pk} created.")
        if not options["now"]:
            self.stdout.write("Analysis queued; a worker (`manage.py db_worker`) will process it.")
            return
        services.run_analysis(run.pk)
        run = AnalysisRun.objects.get(pk=run.pk)
        if run.status != ProcessingStatus.SUCCEEDED:
            raise CommandError(f"Analysis {run.status}: {run.error_code}: {run.error_message}")
        summary = run.summary_statistics
        self.stdout.write(
            self.style.SUCCESS(
                f"Analysis succeeded: {summary.get('concepts', 0)} concepts, "
                f"{summary.get('findings', 0)} findings "
                f"(by severity: {summary.get('findings_by_severity', {})})."
            )
        )
