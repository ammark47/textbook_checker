import getpass
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from rest_framework.authtoken.models import Token


class Command(BaseCommand):
    help = "Create (or update the password of) an API user and print their API token."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("username")
        parser.add_argument("--email", default="")
        parser.add_argument(
            "--password",
            help="Password (prompted when omitted). Prefer the prompt to keep it out of history.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        user_model = get_user_model()
        password: str = options["password"] or getpass.getpass("Password: ")
        user, created = user_model._default_manager.get_or_create(
            username=options["username"], defaults={"email": options["email"]}
        )
        try:
            validate_password(password, user)
        except ValidationError as exc:
            if created:
                user.delete()
            raise CommandError("; ".join(exc.messages)) from exc
        user.set_password(password)
        user.save()
        token, _ = Token.objects.get_or_create(user=user)
        verb = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(f"{verb} user {user.get_username()!r}."))
        self.stdout.write(f"API token: {token.key}")
