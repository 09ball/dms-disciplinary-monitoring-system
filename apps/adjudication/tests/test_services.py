import json
import tempfile
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.db.models.signals import post_save
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Role
from adjudication.models import Sanction, SanctionClass, SanctionStatus, Violation
from adjudication.services import (
    WorkflowError,
    finalize_sanction,
    not_substantiate_incident,
    prior_recurrence,
    substantiate_incident,
)
from audit.models import AuditAction, AuditTrail
from incidents.models import IncidentStatus
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_sanction,
    make_user,
    make_violation,
)


class WorkflowTestCase(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.missing_model = Path(tmp.name) / "missing.joblib"
        self.prefect = make_user(Role.PREFECT)
        self.offense = make_offense(category="CD", severity="MINOR")
        self.student = make_user(Role.STUDENT).student
        self.incident = make_incident(student=self.student, offense=self.offense)

    def substantiate(self, **overrides):
        return substantiate_incident(self.prefect, self.incident, model_path=self.missing_model, **overrides)


class SubstantiationTests(WorkflowTestCase):
    def test_substantiation_freezes_profile_and_creates_a_recommended_sanction(self):
        result = self.substantiate()

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.SUBSTANTIATED)
        self.assertEqual(result.violation.recurrence_count, 0)
        self.assertEqual(result.violation.year_level, self.student.year_level)
        self.assertEqual(result.sanction.status, SanctionStatus.RECOMMENDED)
        self.assertEqual(result.sanction.recommended_sanction, SanctionClass.WARNING)
        self.assertEqual(result.sanction.model_version, "unavailable")
        self.assertFalse(result.recommendation.available)
        self.assertIn('"baseline_sanction": "WARNING"', result.sanction.rule_trace)

        actions = list(AuditTrail.objects.values_list("action", flat=True))
        self.assertEqual(actions, [AuditAction.INCIDENT_SUBSTANTIATED, AuditAction.RECOMMENDATION_GENERATED])
        self.assertEqual(set(AuditTrail.objects.values_list("performed_by", flat=True)), {self.prefect.pk})

    def test_a_trusted_artifact_version_is_persisted_with_the_recommendation(self):
        from adjudication.advisory import train_advisory_model

        model_path = self.missing_model.parent / "trusted.joblib"
        metadata = train_advisory_model(model_path)
        result = substantiate_incident(self.prefect, self.incident, model_path=model_path)
        self.assertEqual(result.sanction.model_version, metadata["model_version"])
        self.assertNotEqual(result.sanction.model_version, "unavailable")
        self.assertTrue(json.loads(result.sanction.rule_trace)["available"])

    def test_recurrence_counts_earlier_same_category_violations_except_vacated_ones(self):
        make_violation(incident=make_incident(student=self.student, offense=self.offense))
        make_violation(
            incident=make_incident(student=self.student, offense=self.offense),
        )
        counted = Violation.objects.order_by("-violation_id").first()
        make_finalized_sanction(violation=counted, final_sanction=SanctionClass.WARNING)
        vacated = make_violation(incident=make_incident(student=self.student, offense=self.offense))
        make_finalized_sanction(
            violation=vacated, final_sanction=SanctionClass.WARNING, status=SanctionStatus.VACATED
        )
        other = make_offense(category="PR", severity="MINOR")
        make_violation(incident=make_incident(student=self.student, offense=other))

        self.assertEqual(prior_recurrence(self.student, "CD"), 2)
        result = self.substantiate()
        self.assertEqual(result.violation.recurrence_count, 2)

    def test_only_an_active_prefect_may_substantiate(self):
        for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                substantiate_incident(make_user(role), self.incident, model_path=self.missing_model)
        self.assertEqual(Violation.objects.count(), 0)

    def test_an_incident_can_be_substantiated_only_once(self):
        self.substantiate()
        with self.assertRaises(WorkflowError):
            self.substantiate()

    def test_not_substantiated_records_no_violation_or_sanction(self):
        not_substantiate_incident(self.prefect, self.incident)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.NOT_SUBSTANTIATED)
        self.assertEqual(Violation.objects.count(), 0)
        self.assertEqual(Sanction.objects.count(), 0)
        (entry,) = AuditTrail.objects.all()
        self.assertEqual(entry.action, AuditAction.INCIDENT_NOT_SUBSTANTIATED)

    def test_a_failure_writing_the_audit_rolls_back_the_whole_substantiation(self):
        def broken(sender, instance, **kwargs):
            raise RuntimeError("audit store down")

        post_save.connect(broken, sender=AuditTrail)
        self.addCleanup(post_save.disconnect, broken, sender=AuditTrail)
        with self.assertRaises(RuntimeError):
            self.substantiate()
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.UNDER_REVIEW)
        self.assertEqual(Violation.objects.count(), 0)
        self.assertEqual(Sanction.objects.count(), 0)


class FinalizationTests(TestCase):
    def setUp(self):
        self.prefect = make_user(Role.PREFECT)
        self.student = make_user(Role.STUDENT).student

    def recommended(self, *, category="CD", severity="MINOR", recurrence=0, year=2):
        offense = make_offense(category=category, severity=severity)
        incident = make_incident(student=self.student, offense=offense)
        violation = make_violation(incident=incident, recurrence_count=recurrence, year_level=year)
        return make_sanction(violation=violation)

    def finalize(self, sanction, **overrides):
        values = {"final_sanction": SanctionClass.WARNING}
        values.update(overrides)
        return finalize_sanction(self.prefect, sanction, **values)

    def test_matching_the_baseline_needs_no_reason_and_is_audited_as_approved(self):
        sanction = self.recommended()
        self.finalize(sanction)
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, SanctionClass.WARNING)
        self.assertIsNone(sanction.override_reason)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.DECISION_APPROVED)

    def test_a_guided_departure_requires_a_circumstance_and_the_circumstances_prefix(self):
        sanction = self.recommended()
        with self.assertRaises(WorkflowError):
            self.finalize(sanction, final_sanction="COMMUNITY_SERVICE", service_activity="Library")
        with self.assertRaises(WorkflowError):
            self.finalize(
                sanction,
                final_sanction="COMMUNITY_SERVICE",
                service_activity="Library",
                circumstances=["M1"],
                justification="I felt like it.",
            )

        self.finalize(
            sanction,
            final_sanction="COMMUNITY_SERVICE",
            service_activity="Library",
            circumstances=["M1"],
            justification="Circumstances: voluntary admission.",
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, SanctionClass.COMMUNITY_SERVICE)
        self.assertEqual(sanction.required_hours, 15)
        self.assertEqual(sanction.service_activity, "Library")
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.DECISION_OVERRIDDEN)

    def test_more_than_one_step_needs_the_exceptional_pathway(self):
        sanction = self.recommended(category="PR", severity="MAJOR")
        with self.assertRaises(WorkflowError):
            self.finalize(sanction, final_sanction="DISMISSAL", justification="Too harsh.")
        self.finalize(
            sanction,
            final_sanction="DISMISSAL",
            justification="Exceptional: repeated harm and obstruction.",
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, SanctionClass.DISMISSAL)
        self.assertEqual(sanction.override_reason, "Exceptional: repeated harm and obstruction.")

    def test_section_4_6_limits_cannot_be_overridden(self):
        minor = self.recommended()
        with self.assertRaises(WorkflowError):
            self.finalize(
                minor,
                final_sanction="DISMISSAL",
                justification="Exceptional: no.",
            )

        grave = self.recommended(category="PR", severity="GRAVE")
        with self.assertRaises(WorkflowError):
            self.finalize(
                grave,
                final_sanction="WARNING",
                justification="Exceptional: no.",
            )

    def test_community_service_terms_require_an_activity(self):
        sanction = self.recommended()
        with self.assertRaises(WorkflowError):
            self.finalize(
                sanction,
                final_sanction="COMMUNITY_SERVICE",
                circumstances=["M1"],
                justification="Circumstances: admitted.",
            )

    def test_only_an_active_prefect_may_finalize(self):
        sanction = self.recommended()
        for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                finalize_sanction(make_user(role), sanction, final_sanction="WARNING")
        self.assertEqual(Sanction.objects.get().status, SanctionStatus.RECOMMENDED)

    def test_a_sanction_cannot_be_finalized_twice(self):
        sanction = self.recommended()
        self.finalize(sanction)
        with self.assertRaises(WorkflowError):
            self.finalize(sanction)

    def test_finalizing_sets_standing_for_a_sanction_that_holds_clearance(self):
        sanction = self.recommended(category="PR", severity="MAJOR")
        self.finalize(
            sanction,
            final_sanction="COMMUNITY_SERVICE",
            service_activity="Library",
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.standing_status, "PENDING_SANCTION")
