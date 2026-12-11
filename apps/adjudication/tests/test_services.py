import json
import tempfile
from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.signals import post_save
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Role
from adjudication import policy
from adjudication.models import Sanction, SanctionClass, SanctionStatus, Violation
from adjudication.rulebook import get_rulebook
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

    def recommended_with_recorded_baseline(
        self, *, baseline, severity="MINOR", category="CD", recurrence=3, year=2
    ):
        """A sanction whose stored trace shows a baseline the current rulebook may not."""
        offense = make_offense(category=category, severity=severity)
        incident = make_incident(student=self.student, offense=offense)
        violation = make_violation(incident=incident, recurrence_count=recurrence, year_level=year)
        trace = {
            "type": "decision_tree_advisory",
            "input": {
                "category": category,
                "severity": severity,
                "recurrence": recurrence,
                "year_level": year,
            },
            "rulebook": {
                "baseline_sanction": baseline,
                "baseline_rule_id": "R-OLD-1",
                "baseline_section": "§4.3.1",
                "baseline_parameters": {},
                "permitted_outcomes": [],
                "departure_policy": {
                    "section": "§4.6",
                    "justification": {"required": True},
                    "limits": [
                        {"limit_id": "L-1", "severity": "MINOR", "rule": "not DISMISSAL"},
                        {
                            "limit_id": "L-2",
                            "severity": "GRAVE",
                            "rule": "not below COMMUNITY_SERVICE",
                        },
                    ],
                },
            },
        }
        return make_sanction(violation=violation, rule_trace=json.dumps(trace))

    def test_matching_the_baseline_needs_no_reason_and_is_audited_as_approved(self):
        sanction = self.recommended()
        self.finalize(sanction)
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, SanctionClass.WARNING)
        self.assertIsNone(sanction.override_reason)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.DECISION_APPROVED)

    def test_an_off_baseline_decision_needs_a_nonblank_written_reason(self):
        sanction = self.recommended()
        audit_before = AuditTrail.objects.count()

        for blank in ("", "   \n\t "):
            with self.subTest(justification=blank), self.assertRaises(ValidationError):
                self.finalize(
                    sanction,
                    final_sanction="COMMUNITY_SERVICE",
                    service_activity="Library",
                    justification=blank,
                )
            sanction.refresh_from_db()
            self.assertEqual(sanction.status, SanctionStatus.RECOMMENDED)
            self.assertIsNone(sanction.final_sanction)
            self.assertIsNone(sanction.decided_by)
            self.assertIsNone(sanction.decided_at)
            self.assertIsNone(sanction.override_reason)
            self.assertEqual(AuditTrail.objects.count(), audit_before)

        reason = "Voluntary admission before the investigation."
        self.finalize(
            sanction,
            final_sanction="COMMUNITY_SERVICE",
            service_activity="Library",
            justification=f"  {reason}  ",
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, SanctionClass.COMMUNITY_SERVICE)
        self.assertEqual(sanction.required_hours, 15)
        self.assertEqual(sanction.service_activity, "Library")
        self.assertEqual(sanction.override_reason, reason)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.DECISION_OVERRIDDEN)

    def test_a_recorded_baseline_is_accepted_without_a_reason_when_the_current_rulebook_differs(self):
        sanction = self.recommended_with_recorded_baseline(baseline=SanctionClass.WARNING)
        current = policy.baseline_outcome(
            get_rulebook(),
            category="CD",
            severity="MINOR",
            recurrence=3,
            year_level=2,
        )
        self.assertEqual(current.sanction_class, SanctionClass.SUSPENSION)

        self.finalize(sanction, final_sanction=SanctionClass.WARNING)

        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, SanctionClass.WARNING)
        self.assertIsNone(sanction.override_reason)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.DECISION_APPROVED)

    def test_a_departure_from_the_recorded_baseline_still_needs_a_written_reason(self):
        sanction = self.recommended_with_recorded_baseline(baseline=SanctionClass.WARNING)
        audit_before = AuditTrail.objects.count()

        with self.assertRaises(ValidationError):
            self.finalize(
                sanction,
                final_sanction=SanctionClass.COMMUNITY_SERVICE,
                service_activity="Library",
                justification="   \n\t ",
            )
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.RECOMMENDED)
        self.assertIsNone(sanction.final_sanction)
        self.assertEqual(AuditTrail.objects.count(), audit_before)

        reason = "Voluntary admission before the investigation."
        self.finalize(
            sanction,
            final_sanction=SanctionClass.COMMUNITY_SERVICE,
            service_activity="Library",
            justification=f"  {reason}  ",
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, SanctionClass.COMMUNITY_SERVICE)
        self.assertEqual(sanction.required_hours, 30)
        self.assertEqual(sanction.override_reason, reason)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.DECISION_OVERRIDDEN)

    def test_the_recorded_policy_still_enforces_the_hard_severity_limits(self):
        minor = self.recommended_with_recorded_baseline(baseline=SanctionClass.WARNING)
        with self.assertRaises(WorkflowError):
            self.finalize(
                minor,
                final_sanction=SanctionClass.DISMISSAL,
                justification="This written reason cannot override the limit.",
            )

        grave = self.recommended_with_recorded_baseline(
            baseline=SanctionClass.COMMUNITY_SERVICE, category="PR", severity="GRAVE"
        )
        with self.assertRaises(WorkflowError):
            self.finalize(
                grave,
                final_sanction=SanctionClass.WARNING,
                justification="This written reason cannot override the limit.",
            )

    def test_a_larger_departure_needs_only_a_written_reason(self):
        sanction = self.recommended(category="PR", severity="MAJOR")
        with self.assertRaises(ValidationError):
            self.finalize(sanction, final_sanction="DISMISSAL")

        reason = "Repeated harm and obstruction documented in the case record."
        self.finalize(sanction, final_sanction="DISMISSAL", justification=f"  {reason}  ")
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, SanctionClass.DISMISSAL)
        self.assertEqual(sanction.override_reason, reason)

    def test_section_4_6_limits_cannot_be_overridden(self):
        minor = self.recommended()
        with self.assertRaises(WorkflowError):
            self.finalize(
                minor,
                final_sanction="DISMISSAL",
                justification="This written reason cannot override the limit.",
            )

        grave = self.recommended(category="PR", severity="GRAVE")
        with self.assertRaises(WorkflowError):
            self.finalize(
                grave,
                final_sanction="WARNING",
                justification="This written reason cannot override the limit.",
            )

    def test_community_service_terms_require_an_activity(self):
        sanction = self.recommended()
        with self.assertRaises(WorkflowError):
            self.finalize(
                sanction,
                final_sanction="COMMUNITY_SERVICE",
                justification="Community service is appropriate.",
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
