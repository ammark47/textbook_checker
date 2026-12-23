from typing import Any

from django.core.management.base import BaseCommand

from apps.analyses import services as analysis_services
from apps.documents import services as document_services


class Command(BaseCommand):
    help = (
        "Re-queue runs whose worker stopped heartbeating and re-dispatch queued runs whose task "
        "was lost. Safe to run repeatedly and concurrently (rows are claimed with SKIP LOCKED)."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        for label, recover in (
            ("ingestion", document_services.recover_ingestions),
            ("analysis", analysis_services.recover_analyses),
        ):
            report = recover()
            self.stdout.write(
                f"{label}: requeued={report.requeued} failed={report.failed} "
                f"redispatched={report.redispatched}"
            )
