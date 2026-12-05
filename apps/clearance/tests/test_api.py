from datetime import date

from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Role
from audit.models import AuditAction, AuditTrail
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_student,
    make_user,
    make_violation,
)


class ClearanceApiTests(TestCase):
    def setUp(self):
        self.officer = make_user(Role.CLEARANCE)
        self.student = make_student(
            student_number="HSU-2030-0001",
            full_name="Private Person",
            standing_status="PENDING_SANCTION",
        )
        self.student_user = make_user(Role.STUDENT, student=self.student)
        self.other_student = make_student(
            student_number="HSU-2030-0002", full_name="Other Person"
        )
        self.other_user = make_user(Role.STUDENT, student=self.other_student)

        offense = make_offense(
            category="PS", severity="MAJOR", offense_name="Secret offense"
        )
        incident = make_incident(
            student=self.student,
            offense=offense,
            description="A confidential narrative.",
        )
        violation = make_violation(incident=incident)
        make_finalized_sanction(
            violation=violation,
            final_sanction="SUSPENSION",
            suspension_days=3,
            effective_from=date(2030, 1, 12),
        )
        self.url = reverse("api_clearance_standing", args=[self.student.student_number])
        self.client.force_login(self.officer)

    def test_a_clearance_officer_gets_only_the_binary_standing_and_the_query_is_audited(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "PENDING_SANCTION"})
        self.assertEqual(set(response.json()), {"status"})

        page = response.content.decode()
        for secret in ("Private Person", "Secret offense", "confidential narrative", "SUSPENSION", "3 day"):
            self.assertNotIn(secret, page)
        (entry,) = AuditTrail.objects.all()
        self.assertEqual(entry.action, AuditAction.CLEARANCE_QUERIED)
        self.assertEqual(entry.performed_by, self.officer)

    def test_a_student_may_query_only_their_own_record(self):
        client = Client()
        client.force_login(self.student_user)
        own = client.get(self.url)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.json(), {"status": "PENDING_SANCTION"})
        self.assertEqual(set(own.json()), {"status"})
        self.assertEqual(AuditTrail.objects.count(), 1)
        self.assertEqual(AuditTrail.objects.get().performed_by, self.student_user)

        other_url = reverse("api_clearance_standing", args=[self.other_student.student_number])
        other = client.get(other_url)
        self.assertEqual(other.status_code, 403)
        self.assertEqual(other["Content-Type"], "application/json")
        self.assertEqual(AuditTrail.objects.count(), 1)

    def test_a_student_cannot_probe_unknown_numbers(self):
        client = Client()
        client.force_login(self.student_user)
        response = client.get(reverse("api_clearance_standing", args=["HSU-2030-9999"]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_an_unknown_number_is_not_found_for_clearance_staff(self):
        response = self.client.get(reverse("api_clearance_standing", args=["HSU-2030-9999"]))
        self.assertEqual(response.status_code, 404)
        self.assertIn("error", response.json())
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_anonymous_and_other_roles_get_json_401_or_403(self):
        self.assertEqual(Client().get(self.url).status_code, 401)
        for role in (Role.REPORTER, Role.PREFECT, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                response = client.get(self.url)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(AuditTrail.objects.count(), 0)
