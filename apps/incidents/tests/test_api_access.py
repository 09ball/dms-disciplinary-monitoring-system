from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Role
from audit.models import AuditAction, AuditTrail
from testsupport.factories import make_incident, make_offense, make_student, make_user

SECRET_DESCRIPTION = "A confidential narrative that must never reach an unauthorized student."
SECRET_LOCATION = "Closed disciplinary office"


class IncidentReadApiTests(TestCase):
    def setUp(self):
        self.owner_reporter = make_user(Role.REPORTER)
        self.other_reporter = make_user(Role.REPORTER)
        self.prefect = make_user(Role.PREFECT)
        self.student_a = make_student(student_number="HSU-2030-1001", full_name="Student A")
        self.student_a_user = make_user(Role.STUDENT, student=self.student_a)
        self.student_b = make_student(student_number="HSU-2030-1002", full_name="Student B")
        offense = make_offense(
            handbook_section="§3.3.2",
            offense_name="Vandalism",
            category="PR",
            severity="MAJOR",
        )
        self.incident = make_incident(
            reporter=self.owner_reporter,
            student=self.student_b,
            offense=offense,
            description=SECRET_DESCRIPTION,
            location=SECRET_LOCATION,
        )
        self.url = reverse("api_incident_detail", args=[self.incident.pk])

    def assert_denied_without_details(self, response):
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response.json()), {"error"})
        body = response.content.decode()
        for secret in (
            SECRET_DESCRIPTION,
            SECRET_LOCATION,
            "Student B",
            "Vandalism",
            self.incident.student.student_number,
        ):
            self.assertNotIn(secret, body)

    def test_student_a_is_denied_student_bs_incident_and_the_attempt_is_audited(self):
        client = Client()
        client.force_login(self.student_a_user)

        response = client.get(self.url)

        self.assert_denied_without_details(response)
        (entry,) = AuditTrail.objects.all()
        self.assertEqual(entry.action, AuditAction.ACCESS_DENIED)
        self.assertEqual(entry.performed_by, self.student_a_user)
        self.assertEqual((entry.entity_name, entry.record_id), ("IncidentReport", self.incident.pk))
        self.assertNotIn(SECRET_DESCRIPTION, str(entry))

    def test_an_unknown_id_and_another_students_id_get_the_same_denial(self):
        client = Client()
        client.force_login(self.student_a_user)

        existing = client.get(self.url)
        unknown = client.get(reverse("api_incident_detail", args=[self.incident.pk + 999_999]))

        self.assert_denied_without_details(existing)
        self.assert_denied_without_details(unknown)
        self.assertEqual(AuditTrail.objects.count(), 2)

    def test_a_reporter_may_read_only_their_own_submission(self):
        client = Client()
        client.force_login(self.owner_reporter)
        own = client.get(self.url)
        self.assertEqual(own.status_code, 200)
        body = own.json()
        self.assertEqual(body["incident_id"], self.incident.pk)
        self.assertEqual(body["description"], SECRET_DESCRIPTION)
        self.assertEqual(body["location"], SECRET_LOCATION)
        self.assertEqual(body["student"]["student_number"], self.student_b.student_number)
        self.assertEqual(body["offense"]["handbook_section"], "§3.3.2")
        self.assertEqual(body["evidence_count"], 0)
        self.assertNotIn("evidence_path", body)
        self.assertNotIn("reported_by", body)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_a_reporter_cannot_read_another_reporters_submission_and_is_audited(self):
        client = Client()
        client.force_login(self.other_reporter)

        response = client.get(self.url)

        self.assert_denied_without_details(response)
        (entry,) = AuditTrail.objects.all()
        self.assertEqual(entry.action, AuditAction.ACCESS_DENIED)
        self.assertEqual(entry.performed_by, self.other_reporter)

    def test_a_prefect_may_read_any_incident(self):
        client = Client()
        client.force_login(self.prefect)

        response = client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["incident_id"], self.incident.pk)
        self.assertEqual(response.json()["description"], SECRET_DESCRIPTION)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_a_prefect_gets_404_for_an_unknown_id(self):
        client = Client()
        client.force_login(self.prefect)
        response = client.get(reverse("api_incident_detail", args=[999_999]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_the_other_authenticated_roles_are_denied_and_audited(self):
        for role in (Role.CLEARANCE, Role.ADMIN):
            client = Client()
            user = make_user(role)
            client.force_login(user)
            with self.subTest(role=role):
                response = client.get(self.url)
                self.assert_denied_without_details(response)
                entry = AuditTrail.objects.filter(performed_by=user).get()
                self.assertEqual(entry.action, AuditAction.ACCESS_DENIED)

    def test_anonymous_requests_get_json_401_and_are_not_audited(self):
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response.json()), {"error"})
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_the_read_endpoint_is_get_only(self):
        client = Client()
        client.force_login(self.prefect)
        self.assertEqual(client.post(self.url).status_code, 405)
        self.assertEqual(AuditTrail.objects.count(), 0)
