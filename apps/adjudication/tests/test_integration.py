from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.models import Role
from adjudication.models import Sanction, SanctionStatus
from adjudication.services import finalize_sanction, substantiate_incident
from appeals.models import AppealStatus
from appeals.services import file_appeal, resolve_appeal
from audit.models import AuditAction, AuditTrail
from clearance.services import lookup_clearance
from testsupport.factories import make_incident, make_offense, make_user


class EndToEndWorkflowTests(TestCase):

    def test_a_guided_decision_stays_clearance_and_an_overturn_clears_it(self):
        prefect = make_user(Role.PREFECT)
        reporter = make_user(Role.REPORTER)
        student = make_user(Role.STUDENT).student
        student_user = student.user_account
        officer = make_user(Role.CLEARANCE)
        incident = make_incident(
            reporter=reporter,
            student=student,
            offense=make_offense(category="CD", severity="MINOR"),
        )

        result = substantiate_incident(prefect, incident, model_path="/nonexistent/model.joblib")
        self.assertEqual(result.sanction.status, SanctionStatus.RECOMMENDED)

        finalize_sanction(
            prefect,
            result.sanction,
            final_sanction="COMMUNITY_SERVICE",
            circumstances=["M1"],
            justification="Circumstances: voluntary admission before investigation.",
            service_activity="Library",
        )
        self.assertEqual(lookup_clearance(officer, student.student_number).standing, "PENDING_SANCTION")

        appeal = file_appeal(student_user, result.sanction, reason="Please review.")
        clearance_during_stay = lookup_clearance(officer, student.student_number)
        self.assertEqual(clearance_during_stay.standing, "PENDING_SANCTION")

        resolve_appeal(
            prefect,
            appeal,
            outcome=AppealStatus.OVERTURNED,
            resolution="The evidence did not establish the incident.",
            now=timezone.now() + timedelta(days=1),
        )
        self.assertEqual(lookup_clearance(officer, student.student_number).standing, "CLEARED")

        sanction = Sanction.objects.get()
        self.assertEqual(sanction.status, SanctionStatus.VACATED)
        actions = set(AuditTrail.objects.values_list("action", flat=True))
        for expected in (
            AuditAction.INCIDENT_SUBSTANTIATED,
            AuditAction.RECOMMENDATION_GENERATED,
            AuditAction.DECISION_OVERRIDDEN,
            AuditAction.APPEAL_FILED,
            AuditAction.APPEAL_OVERTURNED,
            AuditAction.CLEARANCE_QUERIED,
        ):
            self.assertIn(expected, actions)
