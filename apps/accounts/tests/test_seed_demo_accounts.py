from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from accounts.models import Role, UserAccount

PASSWORD = "Harbor-Lantern-42!"

EXPECTED_ACCOUNTS = {
    "demo.admin": ("Demo Admin", Role.ADMIN, None),
    "demo.reporter": ("Demo Reporter", Role.REPORTER, None),
    "demo.prefect": ("Demo Prefect", Role.PREFECT, None),
    "demo.clearance": ("Demo Clearance", Role.CLEARANCE, None),
    "demo.student": ("Demo Student", Role.STUDENT, "HSU-2026-0003"),
}


class SeedDemoAccountsTests(TestCase):
    def seed(self):
        out = StringIO()
        call_command("seed_demo_accounts", stdout=out)
        return out.getvalue()

    def test_the_first_run_creates_every_account_with_a_working_password(self):
        output = self.seed()

        self.assertEqual(UserAccount.objects.count(), len(EXPECTED_ACCOUNTS))
        for username, (full_name, role, student_number) in EXPECTED_ACCOUNTS.items():
            with self.subTest(username=username):
                user = UserAccount.objects.get(username=username)
                self.assertEqual((user.full_name, user.role), (full_name, role))
                self.assertTrue(user.check_password(PASSWORD))
                self.assertEqual(user.student.student_number if student_number else None, student_number)
        self.assertIn("5 created", output)
        self.assertIn("0 skipped", output)

    def test_only_the_student_account_has_a_student_link(self):
        self.seed()

        self.assertEqual(UserAccount.objects.filter(student__isnull=False).count(), 1)
        self.assertEqual(
            UserAccount.objects.get(student__isnull=False).student.student_number,
            "HSU-2026-0003",
        )

    def test_a_second_run_creates_nothing_and_never_touches_an_existing_account(self):
        self.seed()
        admin = UserAccount.objects.get(username="demo.admin")
        admin.set_password("changed-after-seeding-7")
        admin.save()

        output = self.seed()

        self.assertEqual(UserAccount.objects.count(), len(EXPECTED_ACCOUNTS))
        admin.refresh_from_db()
        self.assertTrue(admin.check_password("changed-after-seeding-7"))
        self.assertFalse(admin.check_password(PASSWORD))
        self.assertIn("0 created", output)
        self.assertIn("5 skipped", output)
