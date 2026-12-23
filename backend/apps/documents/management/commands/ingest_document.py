from pathlib import Path
from typing import Any

from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.core.exceptions import ApplicationError
from apps.core.models import ProcessingStatus
from apps.documents import services
from apps.documents.models import IngestionRun


class Command(BaseCommand):
    help = "Upload a local PDF/DOCX for a user and ingest it (queued, or inline with --now)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("path", type=Path)
        parser.add_argument("--user", required=True, help="Username of the document owner.")
        parser.add_argument("--title")
        parser.add_argument(
            "--now",
            action="store_true",
            help="Run ingestion in this process instead of queueing it for a worker.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        path: Path = options["path"]
        if not path.is_file():
            raise CommandError(f"File not found: {path}")
        user_model = get_user_model()
        try:
            owner = user_model._default_manager.get_by_natural_key(options["user"])
        except user_model.DoesNotExist as exc:
            raise CommandError(f"Unknown user {options['user']!r}.") from exc

        with path.open("rb") as source:
            try:
                document, run = services.upload_document(
                    owner=owner,
                    uploaded_file=File(source, name=path.name),
                    title=options["title"],
                    enqueue=not options["now"],
                )
            except ApplicationError as exc:
                raise CommandError(f"{exc.code}: {exc.message}") from exc

        self.stdout.write(f"Document {document.pk} stored; ingestion run {run.pk}.")
        if not options["now"]:
            self.stdout.write("Ingestion queued; a worker (`manage.py db_worker`) will process it.")
            return
        services.run_ingestion(run.pk)
        run = IngestionRun.objects.get(pk=run.pk)
        if run.status == ProcessingStatus.FAILED:
            raise CommandError(f"Ingestion failed: {run.error_code}: {run.error_message}")
        self.stdout.write(
            self.style.SUCCESS(
                f"Ingested {run.page_count} pages, {run.section_count} sections, "
                f"{run.word_count} words."
            )
        )
