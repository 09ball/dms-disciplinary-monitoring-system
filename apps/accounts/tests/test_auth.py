import json
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import AccountStatus, Role, UserAccount
from students.models import Student
from testsupport.factories import make_user

PASSWORD = "a-long-test-password-9"


class SignInTests(TestCase):
    def setUp(self):
        self.reporter = make_user(Role.REPORTER, username="reporter1", password=PASSWORD)

    def sign_in(self, username="reporter1", password=PASSWORD, client=None):
        return (client or self.client).post(reverse("accounts:login"), {"username": username, "password": password})

    def test_valid_credentials_start_a_session_and_lead_to_the_reporter_portal(self):
        response = self.sign_in()
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("home")).status_code, 302)
        self.assertRedirects(self.client.get(reverse("home")), reverse("incidents:reporter_home"))

    def test_a_wrong_password_is_refused_without_saying_which_part_was_wrong(self):
        response = self.sign_in(password="wrong")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please enter a correct username and password")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_an_unknown_user_gets_the_same_refusal(self):
        response = self.sign_in(username="nobody")
        self.assertContains(response, "Please enter a correct username and password")

    def test_an_inactive_account_cannot_sign_in_even_with_the_right_password(self):
        make_user(Role.REPORTER, username="gone", password=PASSWORD, status=AccountStatus.INACTIVE)
        response = self.sign_in(username="gone")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_an_account_without_a_password_cannot_sign_in(self):
        make_user(Role.REPORTER, username="nopass")
        self.sign_in(username="nopass", password="")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_the_session_cookie_is_http_only_secure_and_same_site(self):
        self.sign_in()
        cookie = self.client.cookies["sessionid"]
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie["secure"])
        self.assertEqual(cookie["samesite"], "Lax")

    def test_an_account_deactivated_mid_session_is_signed_out_at_the_next_request(self):
        self.sign_in()
        self.assertEqual(self.client.get(reverse("incidents:reporter_home")).status_code, 200)
        UserAccount.objects.filter(pk=self.reporter.pk).update(status=AccountStatus.INACTIVE)
        self.assertEqual(self.client.get(reverse("incidents:reporter_home")).status_code, 302)

    def test_signing_out_needs_a_post_and_ends_the_session(self):
        self.sign_in()
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.assertEqual(self.client.post(reverse("accounts:logout")).status_code, 302)
        self.assertRedirects(self.client.get(reverse("incidents:reporter_home")),
                             reverse("accounts:login") + "?next=" + reverse("incidents:reporter_home"))

    def test_a_signed_in_user_visiting_the_sign_in_page_is_sent_on(self):
        self.sign_in()
        self.assertEqual(self.client.get(reverse("accounts:login")).status_code, 302)

    def test_required_fields_are_marked_with_a_legend(self):
        page = Client().get(reverse("accounts:login")).content.decode()
        for label in ("Username", "Password"):
            with self.subTest(label=label):
                self.assertIn(f'{label} <span class="required-marker"', page)
        self.assertIn('<span class="required-marker" aria-hidden="true">*</span> Required', page)

    def test_the_sign_in_page_is_vertically_centered_between_navbar_and_footer(self):
        page = Client().get(reverse("accounts:login")).content.decode()
        self.assertIn('class="container py-4 flex-grow-1 d-flex flex-column"', page)
        self.assertIn('class="my-auto"', page)


class RoleLandingTests(TestCase):
    def landing(self, role):
        client = Client()
        client.force_login(make_user(role))
        return client.get(reverse("home"))

    def test_anonymous_visitors_go_to_sign_in(self):
        self.assertRedirects(Client().get(reverse("home")), reverse("accounts:login"))

    def test_reporters_and_administrators_go_to_their_portals(self):
        self.assertRedirects(self.landing(Role.REPORTER), reverse("incidents:reporter_home"), fetch_redirect_response=False)
        self.assertRedirects(self.landing(Role.ADMIN), reverse("admin:index"), fetch_redirect_response=False)

    def test_every_role_lands_on_its_portal(self):
        for role, destination in (
            (Role.STUDENT, reverse("students:home")),
            (Role.PREFECT, reverse("adjudication:home")),
            (Role.CLEARANCE, reverse("clearance:lookup")),
        ):
            with self.subTest(role=role):
                self.assertRedirects(
                    self.landing(role), destination, fetch_redirect_response=False
                )


class AdminSiteTests(TestCase):

    def test_only_the_administrator_may_use_the_admin_site(self):
        for role in (Role.STUDENT, Role.REPORTER, Role.PREFECT, Role.CLEARANCE):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                response = client.get(reverse("admin:index"))
                self.assertEqual(response.status_code, 302)
                self.assertIn("/admin/login/", response["Location"])
        admin_client = Client()
        admin_client.force_login(make_user(Role.ADMIN))
        self.assertEqual(admin_client.get(reverse("admin:index")).status_code, 200)

    def test_disciplinary_records_are_not_reachable_through_the_admin_site(self):
        admin_client = Client()
        admin_client.force_login(make_user(Role.ADMIN))
        for path in (
            "/admin/audit/audittrail/", "/admin/adjudication/sanction/", "/admin/appeals/appeal/",
            "/admin/incidents/incidentreport/", "/admin/students/student/", "/admin/monitoring/servicelog/",
        ):
            with self.subTest(path=path):
                self.assertEqual(admin_client.get(path).status_code, 404)
        self.assertEqual(admin_client.get("/admin/accounts/useraccount/").status_code, 200)

    def test_the_administrator_can_create_an_account_with_a_hashed_password(self):
        admin_client = Client()
        admin_client.force_login(make_user(Role.ADMIN))
        response = admin_client.post(
            "/admin/accounts/useraccount/add/",
            {"username": "newreporter", "full_name": "New Reporter", "role": Role.REPORTER,
             "status": AccountStatus.ACTIVE, "password1": PASSWORD, "password2": PASSWORD},
        )
        self.assertEqual(response.status_code, 302)
        created = UserAccount.objects.get(username="newreporter")
        self.assertEqual(created.role, Role.REPORTER)
        self.assertTrue(created.check_password(PASSWORD))
        self.assertTrue(created.password.startswith("pbkdf2_sha256$"))


class CreateUserCommandTests(TestCase):
    def run_command(self, *args, password=PASSWORD):
        with mock.patch.dict(os.environ, {"TEST_NEW_PASSWORD": password}):
            out = StringIO()
            call_command("create_user", *args, "--password-env", "TEST_NEW_PASSWORD", stdout=out)
            return out.getvalue()

    def test_it_creates_an_account_that_can_sign_in(self):
        output = self.run_command("--username", "prefect1", "--full-name", "Pat Prefect", "--role", "PREFECT")
        self.assertIn("Created", output)
        user = UserAccount.objects.get(username="prefect1")
        self.assertEqual((user.role, user.full_name), (Role.PREFECT, "Pat Prefect"))
        self.assertTrue(self.client.login(username="prefect1", password=PASSWORD))

    def test_a_weak_password_is_refused_and_nothing_is_created(self):
        with self.assertRaises(CommandError):
            self.run_command("--username", "weak", "--full-name", "W", "--role", "REPORTER", password="12345678")
        self.assertFalse(UserAccount.objects.filter(username="weak").exists())

    def test_a_missing_password_variable_is_an_error(self):
        with self.assertRaises(CommandError):
            call_command("create_user", "--username", "x", "--full-name", "X", "--role", "REPORTER",
                         "--password-env", "NO_SUCH_VARIABLE_SET")


class CreateSuperuserTests(TestCase):
    def test_createsuperuser_makes_the_first_system_administrator(self):
        env = {"DJANGO_SUPERUSER_PASSWORD": PASSWORD, "DJANGO_SUPERUSER_FULL_NAME": "First Admin"}
        with mock.patch.dict(os.environ, env):
            call_command("createsuperuser", interactive=False, username="admin1")

        admin = UserAccount.objects.get(username="admin1")
        self.assertEqual((admin.role, admin.full_name), (Role.ADMIN, "First Admin"))
        self.assertTrue(admin.check_password(PASSWORD))
        self.assertTrue(admin.is_staff)


class CreateStudentAccountTests(TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sis_file = Path(tmp.name) / "students.json"
        sis_file.write_text(json.dumps({"students": [
            {"student_number": "HSU-2030-0001", "full_name": "Alex Sample", "program": "BS Testing", "year_level": 3, "enrolled": True},
            {"student_number": "HSU-2030-0002", "full_name": "Sam Leave", "program": "BS Testing", "year_level": 2, "enrolled": False},
            {"student_number": "HSU-2030-0003", "full_name": "Kit Second", "program": "BS Testing", "year_level": 1, "enrolled": True},
        ]}))
        override = override_settings(SIS_SIMULATED_DATA=sis_file)
        override.enable()
        self.addCleanup(override.disable)

    def run_command(self, *args, password=PASSWORD):
        with mock.patch.dict(os.environ, {"TEST_NEW_PASSWORD": password}):
            call_command("create_user", *args, "--password-env", "TEST_NEW_PASSWORD", stdout=StringIO())

    def student_args(self, username="stu1", number="hsu-2030-0001"):
        return ("--username", username, "--full-name", "Alex Sample", "--role", "STUDENT", "--student-number", number)

    def test_the_account_is_linked_to_the_student_found_in_the_sis(self):
        self.run_command(*self.student_args())

        user = UserAccount.objects.get(username="stu1")
        self.assertEqual(user.role, Role.STUDENT)
        self.assertEqual(user.student.student_number, "HSU-2030-0001")
        self.assertEqual((user.student.full_name, user.student.year_level), ("Alex Sample", 3))
        self.assertTrue(self.client.login(username="stu1", password=PASSWORD))

    def test_a_student_number_is_required_for_a_student_account_and_refused_for_others(self):
        with self.assertRaisesMessage(CommandError, "--student-number is required"):
            self.run_command("--username", "s", "--full-name", "S", "--role", "STUDENT")
        with self.assertRaisesMessage(CommandError, "only for STUDENT accounts"):
            self.run_command("--username", "r", "--full-name", "R", "--role", "REPORTER", "--student-number", "HSU-2030-0001")
        self.assertEqual(UserAccount.objects.count(), 0)

    def test_unknown_and_not_enrolled_students_get_no_account_and_leave_nothing_behind(self):
        for number in ("HSU-2030-9999", "HSU-2030-0002"):
            with self.subTest(number=number), self.assertRaisesMessage(CommandError, "No enrolled student"):
                self.run_command(*self.student_args(number=number))
        self.assertEqual((UserAccount.objects.count(), Student.objects.count()), (0, 0))

    def test_an_unreachable_sis_is_reported(self):
        with override_settings(SIS_SIMULATED_DATA=Path("/nonexistent/students.json")):
            with self.assertRaisesMessage(CommandError, "not available"):
                self.run_command(*self.student_args())

    def test_a_failure_while_creating_the_account_does_not_leave_the_student_row_behind(self):
        with self.assertRaises(CommandError):
            self.run_command(*self.student_args(), password="12345678")
        self.assertEqual((UserAccount.objects.count(), Student.objects.count()), (0, 0))

    def test_a_taken_username_does_not_leave_the_new_student_row_behind(self):
        self.run_command(*self.student_args(username="taken", number="HSU-2030-0001"))
        self.assertEqual(Student.objects.count(), 1)

        with self.assertRaises(CommandError):
            self.run_command(*self.student_args(username="taken", number="HSU-2030-0003"))

        self.assertEqual(list(Student.objects.values_list("student_number", flat=True)), ["HSU-2030-0001"])

    def test_a_student_can_have_only_one_account(self):
        self.run_command(*self.student_args(username="first"))
        with self.assertRaises(CommandError):
            self.run_command(*self.student_args(username="second"))
        self.assertEqual(UserAccount.objects.filter(role=Role.STUDENT).count(), 1)
