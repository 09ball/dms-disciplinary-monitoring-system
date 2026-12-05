from django.test import TestCase

from students.models import StandingStatus, Student
from students.services import LookupOutcome, lookup_student, record_student
from students.sis import SISRecord
from testsupport.factories import make_student
from testsupport.sis import FakeSIS


class LookupStudentTests(TestCase):
    def test_a_valid_student_is_found_with_their_sis_details_and_nothing_is_stored(self):
        sis = FakeSIS().add("HSU-2030-0001", full_name="Alex Sample", program="BS Testing", year_level=3)

        result = lookup_student("HSU-2030-0001", sis=sis)

        self.assertEqual(result.outcome, LookupOutcome.FOUND)
        self.assertEqual(
            (result.record.student_number, result.record.full_name, result.record.program, result.record.year_level),
            ("HSU-2030-0001", "Alex Sample", "BS Testing", 3),
        )
        self.assertEqual(Student.objects.count(), 0)

    def test_input_is_trimmed_and_case_insensitive(self):
        sis = FakeSIS().add("HSU-2030-0001")
        result = lookup_student("  hsu-2030-0001 ", sis=sis)
        self.assertEqual(result.outcome, LookupOutcome.FOUND)
        self.assertEqual(result.record.student_number, "HSU-2030-0001")

    def test_unknown_and_not_enrolled_students_look_the_same(self):
        sis = FakeSIS().add("HSU-2030-0002", enrolled=False)
        for number in ("HSU-2030-9999", "HSU-2030-0002"):
            result = lookup_student(number, sis=sis)
            self.assertEqual(result.outcome, LookupOutcome.NOT_FOUND)
            self.assertIsNone(result.record)

    def test_an_unavailable_sis_is_reported_not_guessed(self):
        result = lookup_student("HSU-2030-0001", sis=FakeSIS(unavailable=True))
        self.assertEqual(result.outcome, LookupOutcome.UNAVAILABLE)
        self.assertIsNone(result.record)

    def test_a_malformed_number_is_rejected_without_asking_the_sis(self):
        sis = FakeSIS().add("HSU-2030-0001")
        for bad in ("", "   ", "x" * 40, "HSU 2030;DROP", "ab", None):
            result = lookup_student(bad, sis=sis)
            self.assertEqual(result.outcome, LookupOutcome.NOT_FOUND, bad)
        self.assertEqual(sis.calls, [])


class MismatchedAdapter:

    def validate_student(self, student_number):
        from students.sis import SISResult, SISStatus

        return SISResult(SISStatus.VALID, SISRecord("HSU-2030-0099", "Someone Else", "BS Other", 1))


class AdapterContractTests(TestCase):
    def test_details_for_a_different_student_are_never_accepted_for_the_requested_number(self):
        result = lookup_student("HSU-2030-0001", sis=MismatchedAdapter())
        self.assertEqual(result.outcome, LookupOutcome.UNAVAILABLE)
        self.assertIsNone(result.record)


class RecordStudentTests(TestCase):
    record = SISRecord("HSU-2030-0001", "Alex Sample", "BS Testing", 3)

    def test_the_student_is_stored_locally_with_sis_details_and_cleared_standing(self):
        student = record_student(self.record)

        self.assertEqual(Student.objects.filter(student_number="HSU-2030-0001").count(), 1)
        self.assertEqual((student.full_name, student.program, student.year_level), ("Alex Sample", "BS Testing", 3))
        self.assertEqual(student.standing_status, StandingStatus.CLEARED)

    def test_recording_again_refreshes_the_details_without_duplicating(self):
        record_student(self.record)
        student = record_student(SISRecord("HSU-2030-0001", "Alex Sample", "BS Promoted", 4))

        self.assertEqual(Student.objects.count(), 1)
        self.assertEqual((student.program, student.year_level), ("BS Promoted", 4))

    def test_refreshing_from_the_sis_never_resets_the_students_standing(self):
        make_student(student_number="HSU-2030-0001", standing_status=StandingStatus.PENDING_SANCTION)

        student = record_student(self.record)

        self.assertEqual(student.standing_status, StandingStatus.PENDING_SANCTION)
