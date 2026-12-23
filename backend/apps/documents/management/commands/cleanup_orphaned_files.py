from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from apps.documents.storage import delete_stored_file, find_orphaned_files


class Command(BaseCommand):
    help = (
        "List stored originals that no document references (left behind when a file deletion "
        "failed or an upload transaction rolled back). Nothing is deleted without --delete."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--older-than-minutes",
            type=int,
            default=60,
            help="Ignore files younger than this; uploads write the file before committing.",
        )
        parser.add_argument("--delete", action="store_true", help="Delete the orphaned files.")

    def handle(self, *args: Any, **options: Any) -> None:
        minutes = max(options["older_than_minutes"], 0)
        orphans = find_orphaned_files(older_than=timedelta(minutes=minutes))
        for name in orphans:
            self.stdout.write(name)
            if options["delete"]:
                delete_stored_file(name)
        action = "Deleted" if options["delete"] else "Found (dry run; pass --delete to remove)"
        self.stdout.write(f"{action} {len(orphans)} orphaned file(s).")
