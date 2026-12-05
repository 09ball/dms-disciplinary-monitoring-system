from django.test import TestCase

from incidents.models import Offense
from testsupport.db import refused_by_database
from testsupport.factories import make_incident, make_offense


class OffenseConstraintTests(TestCase):
    def test_a_handbook_section_identifies_one_offense(self):
        make_offense(handbook_section="§8.1.1")
        with refused_by_database(self, "UNIQUE KEY constraint", "incidents_offense"):
            Offense.objects.create(handbook_section="§8.1.1", offense_name="Dup", category="CD", severity="MINOR")

    def test_category_and_severity_must_come_from_the_rulebook_vocabulary(self):
        with refused_by_database(self, "incidents_offense_category_valid"):
            make_offense(category="ZZ")
        with refused_by_database(self, "incidents_offense_severity_valid"):
            make_offense(severity="CRITICAL")


class IncidentReportTests(TestCase):
    def test_status_must_be_approved(self):
        with refused_by_database(self, "incidents_incidentreport_status_valid"):
            make_incident(status="CLOSED")

    def test_a_new_incident_is_under_review_with_no_evidence(self):
        incident = make_incident()
        self.assertEqual(incident.status, "UNDER_REVIEW")
        self.assertEqual(incident.evidence_paths, [])

    def test_evidence_paths_are_read_from_the_single_evidence_path_column(self):
        incident = make_incident(evidence_path='["incidents/1/a.jpg", "incidents/1/b.pdf"]')
        self.assertEqual(incident.evidence_paths, ["incidents/1/a.jpg", "incidents/1/b.pdf"])

    def test_evidence_path_must_be_a_json_list_as_far_as_the_database_is_concerned(self):
        rule = "incidents_incidentreport_evidence_path_is_json_list"
        for bad in ("", "not json", '{"a": 1}', '"text"', "null", "[unterminated", " []"):
            with self.subTest(value=bad), refused_by_database(self, rule):
                make_incident(evidence_path=bad)
        make_incident(evidence_path="[]")
        make_incident(evidence_path='["incidents/1/a.jpg", "incidents/1/b.pdf"]')

    def test_a_list_of_the_wrong_things_is_an_error_when_read_not_silently_empty(self):
        incident = make_incident(evidence_path="[1, 2]")
        with self.assertRaises(ValueError):
            incident.evidence_paths
