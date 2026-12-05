from django.test import TestCase

from students.models import Student
from testsupport.db import refused_by_database
from testsupport.factories import make_student


class StudentConstraintTests(TestCase):
    def test_year_level_must_be_between_1_and_4(self):
        for good in (1, 2, 3, 4):
            make_student(year_level=good)
        for bad in (0, 5):
            with refused_by_database(self, "students_student_year_level_1_to_4"):
                make_student(year_level=bad)

    def test_student_numbers_are_unique(self):
        make_student(student_number="HSU-2030-5000")
        with refused_by_database(self, "UNIQUE KEY constraint", "students_student"):
            Student.objects.create(student_number="HSU-2030-5000", full_name="Dup", program="BS X", year_level=1)

    def test_standing_defaults_to_cleared_and_only_approved_values_are_stored(self):
        self.assertEqual(make_student().standing_status, "CLEARED")
        make_student(standing_status="PENDING_SANCTION")
        with refused_by_database(self, "students_student_standing_status_valid"):
            make_student(standing_status="BLOCKED")
