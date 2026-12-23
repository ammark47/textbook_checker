from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection
from django.db.models import Min
from django.utils import timezone
from django_tasks_db.models import DBTaskResult


class Command(BaseCommand):
    help = (
        "Container health check for the task worker: fails when the database is unreachable or "
        "the oldest runnable task has waited longer than --max-wait-seconds (a stalled worker)."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--max-wait-seconds",
            type=int,
            default=1800,
            help="Longest acceptable wait for a runnable task. Analyses of large books run for "
            "minutes, so keep this well above the longest expected task.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            connection.ensure_connection()
        except Exception as exc:
            raise CommandError(f"Database unavailable: {type(exc).__name__}") from exc
        oldest = DBTaskResult.objects.ready().aggregate(oldest=Min("enqueued_at"))["oldest"]
        if oldest is None:
            self.stdout.write("ok: no runnable tasks waiting")
            return
        waited = timezone.now() - oldest
        if waited > timedelta(seconds=options["max_wait_seconds"]):
            raise CommandError(f"Oldest runnable task has waited {int(waited.total_seconds())}s.")
        self.stdout.write(f"ok: oldest runnable task waited {int(waited.total_seconds())}s")
