import json
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from students.sis import SimulatedSISClient, SISStatus

STUDENTS = [
    {"student_number": "HSU-2030-0001", "full_name": "Alex Sample", "program": "BS Testing", "year_level": 3, "enrolled": True},
    {"student_number": "HSU-2030-0002", "full_name": "Sam Leave", "program": "BS Testing", "year_level": 2, "enrolled": False},
    {"student_number": "HSU-2030-0003", "full_name": "Bad Year", "program": "BS Testing", "year_level": 9, "enrolled": True},
    {"student_number": "HSU-2030-0004", "full_name": "No Program", "year_level": 1, "enrolled": True},
]


class SimulatedSISClientTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "students.json"
        self.path.write_text(json.dumps({"students": STUDENTS}))

    def sis_client(self):
        return SimulatedSISClient(self.path)

    def test_an_enrolled_student_is_valid_and_carries_their_details(self):
        result = self.sis_client().validate_student("HSU-2030-0001")
        self.assertEqual(result.status, SISStatus.VALID)
        self.assertEqual(result.record.full_name, "Alex Sample")
        self.assertEqual(result.record.program, "BS Testing")
        self.assertEqual(result.record.year_level, 3)

    def test_an_unknown_number_is_not_found(self):
        result = self.sis_client().validate_student("HSU-2030-9999")
        self.assertEqual(result.status, SISStatus.NOT_FOUND)
        self.assertIsNone(result.record)

    def test_a_student_who_is_not_enrolled_is_reported_without_details(self):
        result = self.sis_client().validate_student("HSU-2030-0002")
        self.assertEqual(result.status, SISStatus.NOT_ENROLLED)
        self.assertIsNone(result.record)

    def test_a_missing_data_file_is_unavailable_not_an_exception(self):
        result = SimulatedSISClient(Path(self.tmp.name) / "absent.json").validate_student("HSU-2030-0001")
        self.assertEqual(result.status, SISStatus.UNAVAILABLE)

    def test_a_corrupt_data_file_is_unavailable(self):
        self.path.write_text("{not json")
        self.assertEqual(self.sis_client().validate_student("HSU-2030-0001").status, SISStatus.UNAVAILABLE)

    def test_a_record_outside_the_supported_year_levels_fails_closed(self):
        self.assertEqual(self.sis_client().validate_student("HSU-2030-0003").status, SISStatus.UNAVAILABLE)

    def test_a_record_missing_a_required_field_fails_closed(self):
        self.assertEqual(self.sis_client().validate_student("HSU-2030-0004").status, SISStatus.UNAVAILABLE)

    def test_one_bad_record_does_not_affect_other_students(self):
        self.assertEqual(self.sis_client().validate_student("HSU-2030-0001").status, SISStatus.VALID)
