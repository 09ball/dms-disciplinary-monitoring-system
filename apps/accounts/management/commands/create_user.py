import os
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Role, UserAccount
from students.services import lookup_student, record_student, student_problem


class Command(BaseCommand):
    help = (
        "Create a user account. The password comes from --password-env or an interactive prompt. "
        "A STUDENT account is linked to a student found, and currently enrolled, in the SIS."
    )

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--full-name", required=True)
        parser.add_argument("--role", required=True, choices=Role.values)
        parser.add_argument("--student-number", help="The student's number in the SIS. Required for, and only for, STUDENT.")
        parser.add_argument("--password-env", help="Name of an environment variable holding the password.")

    def handle(self, *args, username, full_name, role, student_number=None, password_env=None, **options):
        if role == Role.STUDENT and not student_number:
            raise CommandError("--student-number is required for a STUDENT account.")
        if role != Role.STUDENT and student_number:
            raise CommandError("--student-number is only for STUDENT accounts.")
        password = self._password(password_env)

        try:
            validate_password(password)
            with transaction.atomic():
                student = self._student(student_number) if role == Role.STUDENT else None
                user = UserAccount.objects.create_user(username, password, full_name=full_name, role=role, student=student)
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from error
        self.stdout.write(self.style.SUCCESS(f"Created {user.get_role_display()} account '{user.username}'."))

    def _password(self, password_env):
        if password_env:
            password = os.environ.get(password_env)
            if not password:
                raise CommandError(f"Environment variable {password_env} is empty or not set.")
            return password
        password = getpass("Password: ")
        if password != getpass("Password (again): "):
            raise CommandError("The passwords do not match.")
        return password

    @staticmethod
    def _student(student_number):
        lookup = lookup_student(student_number)
        if problem := student_problem(lookup):
            raise CommandError(problem)
        return record_student(lookup.record)
