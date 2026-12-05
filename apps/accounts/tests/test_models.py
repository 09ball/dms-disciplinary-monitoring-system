from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase

from accounts.models import AccountStatus, Role, UserAccount
from testsupport.db import refused_by_database
from testsupport.factories import make_student, make_user


class UserAccountRuleTests(TestCase):
    def test_a_student_account_is_linked_to_exactly_one_student(self):
        student = make_student()
        user = UserAccount.objects.create_user("stu1", None, full_name="Stu", role=Role.STUDENT, student=student)
        self.assertEqual(user.student, student)
        self.assertEqual(student.user_account, user)

    def test_only_student_accounts_may_be_linked_to_a_student(self):
        with refused_by_database(self, "accounts_useraccount_student_link_iff_student_role"):
            UserAccount.objects.create(username="r1", full_name="R", role=Role.REPORTER, student=make_student())

    def test_a_student_account_without_a_student_is_refused_by_the_database(self):
        with refused_by_database(self, "accounts_useraccount_student_link_iff_student_role"):
            UserAccount.objects.create(username="s1", full_name="S", role=Role.STUDENT)

    def test_the_manager_reports_the_same_rule_as_a_validation_error(self):
        with self.assertRaises(ValidationError):
            UserAccount.objects.create_user("s2", None, full_name="S", role=Role.STUDENT)
        with self.assertRaises(ValidationError):
            UserAccount.objects.create_user("r2", None, full_name="R", role=Role.REPORTER, student=make_student())

    def test_a_student_has_at_most_one_account_but_many_students_may_have_none(self):
        student = make_student()
        UserAccount.objects.create_user("a", None, full_name="A", role=Role.STUDENT, student=student)
        with refused_by_database(self, "unique index", "accounts_useraccount_student_id"):
            UserAccount.objects.create(username="b", full_name="B", role=Role.STUDENT, student=student)
        make_user(Role.REPORTER)
        make_user(Role.REPORTER)

    def test_usernames_are_unique(self):
        make_user(Role.REPORTER, username="same")
        with refused_by_database(self, "UNIQUE KEY constraint", "accounts_useraccount"):
            UserAccount.objects.create(username="same", full_name="X", role=Role.REPORTER)

    def test_role_and_status_must_come_from_the_approved_lists(self):
        with refused_by_database(self, "accounts_useraccount_role_valid"):
            UserAccount.objects.create(username="x", full_name="X", role="DAO")
        with refused_by_database(self, "accounts_useraccount_status_valid"):
            UserAccount.objects.create(username="y", full_name="Y", role=Role.REPORTER, status="SUSPENDED")

    def test_the_five_approved_roles_exist_and_there_is_no_dao(self):
        self.assertEqual(set(Role.values), {"STUDENT", "REPORTER", "PREFECT", "CLEARANCE", "ADMIN"})


class PasswordStorageTests(TestCase):
    def test_the_password_is_stored_hashed_in_the_approved_password_hash_column(self):
        user = make_user(Role.REPORTER, password="correct horse battery staple")

        with connection.cursor() as cursor:
            cursor.execute("SELECT password_hash FROM accounts_useraccount WHERE user_id = %s", [user.pk])
            stored = cursor.fetchone()[0]

        self.assertNotIn("correct horse", stored)
        self.assertTrue(stored.startswith("pbkdf2_sha256$"))
        self.assertTrue(user.check_password("correct horse battery staple"))
        self.assertFalse(user.check_password("wrong"))

    def test_an_account_created_without_a_password_cannot_sign_in(self):
        user = make_user(Role.REPORTER)
        self.assertFalse(user.has_usable_password())

    def test_an_inactive_account_reports_itself_inactive(self):
        user = make_user(Role.REPORTER, status=AccountStatus.INACTIVE)
        self.assertFalse(user.is_active)
