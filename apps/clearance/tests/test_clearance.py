from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Role
from clearance.services import lookup_clearance
from audit.models import AuditAction, AuditTrail
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_student,
    make_user,
    make_violation,
)


class ClearanceServiceTests(TestCase):
    def setUp(self):
        self.officer = make_user(Role.CLEARANCE)
        self.student = make_student(student_number="HSU-2030-0001", full_name="Private Person", standing_status="PENDING_SANCTION")
        offense = make_offense(category="PS", severity="MAJOR")
        violation = make_violation(incident=make_incident(student=self.student, offense=offense))
        make_finalized_sanction(
            violation=violation,
            final_sanction="SUSPENSION",
            suspension_days=3,
            effective_from="2030-01-12",
        )

    def test_it_returns_only_the_binary_standing_and_audits_the_query(self):
        result = lookup_clearance(self.officer, self.student.student_number)
        self.assertTrue(result.found)
        self.assertEqual(result.standing, "PENDING_SANCTION")
        self.assertEqual(result, type(result)(found=True, standing="PENDING_SANCTION"))
        (entry,) = AuditTrail.objects.all()
        self.assertEqual(entry.action, AuditAction.CLEARANCE_QUERIED)
        self.assertEqual(entry.performed_by, self.officer)

    def test_an_unknown_number_is_not_found_and_is_not_audited(self):
        result = lookup_clearance(self.officer, "HSU-2030-9999")
        self.assertFalse(result.found)
        self.assertIsNone(result.standing)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_only_clearance_staff_may_look_up_standing(self):
        from django.core.exceptions import PermissionDenied

        for role in (Role.REPORTER, Role.PREFECT, Role.STUDENT, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                lookup_clearance(make_user(role), self.student.student_number)


class ClearancePortalTests(TestCase):
    def setUp(self):
        self.officer = make_user(Role.CLEARANCE)
        self.student = make_student(student_number="HSU-2030-0001", full_name="Private Person", standing_status="PENDING_SANCTION")
        offense = make_offense(category="PS", severity="MAJOR", offense_name="Secret offense")
        incident = make_incident(
            student=self.student, offense=offense, description="A confidential narrative."
        )
        violation = make_violation(incident=incident)
        make_finalized_sanction(
            violation=violation, final_sanction="SUSPENSION", suspension_days=3, effective_from="2030-01-12"
        )

    def test_the_page_shows_standing_and_never_the_students_details(self):
        client = Client()
        client.force_login(self.officer)
        response = client.get(reverse("clearance:lookup"), {"student_number": self.student.student_number})
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn("Student HSU-2030-0001 has a pending sanction.", page)
        for secret in ("Private Person", "Secret offense", "confidential narrative", "SUSPENSION", "3 day"):
            self.assertNotIn(secret, page)

    def test_a_cleared_student_is_named_in_a_full_sentence(self):
        cleared = make_student(student_number="HSU-2030-0002", full_name="Another Private Person")
        client = Client()
        client.force_login(self.officer)
        response = client.get(reverse("clearance:lookup"), {"student_number": cleared.student_number.lower()})
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn("Student HSU-2030-0002 is clear.", page)
        self.assertNotIn("Another Private Person", page)

    def test_only_clearance_staff_reach_the_portal(self):
        url = reverse("clearance:lookup")
        self.assertEqual(Client().get(url).status_code, 302)
        for role in (Role.REPORTER, Role.PREFECT, Role.STUDENT, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                self.assertEqual(client.get(url).status_code, 403)
