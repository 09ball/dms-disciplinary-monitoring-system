from dataclasses import dataclass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Role, UserAccount
from students.services import lookup_student, record_student, student_problem


# POC only. These are fixed, well-known credentials for the demonstration stack;
# never reuse them in a real deployment.
POC_DEMO_PASSWORD = "Harbor-Lantern-42!"


@dataclass(frozen=True)
class DemoAccount:
    username: str
    full_name: str
    role: str
    student_number: str | None = None


DEMO_ACCOUNTS = (
    DemoAccount("demo.admin", "Demo Admin", Role.ADMIN),
    DemoAccount("demo.reporter", "Demo Reporter", Role.REPORTER),
    DemoAccount("demo.prefect", "Demo Prefect", Role.PREFECT),
    DemoAccount("demo.clearance", "Demo Clearance", Role.CLEARANCE),
    DemoAccount("demo.student", "Demo Student", Role.STUDENT, "HSU-2026-0003"),
)


class Command(BaseCommand):
    help = (
        "Create one account per role for the POC demonstration. Safe to repeat: an account that "
        "already exists is skipped and never changed, including its password."
    )

    def handle(self, *args, **options):
        created = 0
        skipped = 0
        for account in DEMO_ACCOUNTS:
            if UserAccount.objects.filter(username=account.username).exists():
                self.stdout.write(f"{account.username}: exists — skipped")
                skipped += 1
                continue

            try:
                validate_password(POC_DEMO_PASSWORD)
                with transaction.atomic():
                    student = self._student(account) if account.student_number else None
                    UserAccount.objects.create_user(
                        account.username,
                        POC_DEMO_PASSWORD,
                        full_name=account.full_name,
                        role=account.role,
                        student=student,
                    )
            except ValidationError as error:
                raise CommandError(f"Could not create '{account.username}': {'; '.join(error.messages)}") from error
            except CommandError as error:
                raise CommandError(f"Could not create '{account.username}': {error}") from error

            self.stdout.write(self.style.SUCCESS(f"{account.username}: created"))
            created += 1

        self.stdout.write(f"Demo accounts: {created} created, {skipped} skipped.")

    @staticmethod
    def _student(account):
        lookup = lookup_student(account.student_number)
        if problem := student_problem(lookup):
            raise CommandError(problem)
        return record_student(lookup.record)
