import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import Role
from adjudication.advisory import clear_model_cache, load_advisory_model
from adjudication.models import SanctionClass, SanctionStatus
from adjudication.rulebook import get_rulebook
from adjudication.services import finalize_sanction, substantiate_incident
from audit.models import AuditAction, AuditTrail
from incidents.models import Offense
from testsupport.factories import make_incident, make_student, make_user, make_violation


class D5ScenarioTests(TestCase):
    def setUp(self):
        self.prefect = make_user(Role.PREFECT)
        self.reporter = make_user(Role.REPORTER)
        self.rulebook = get_rulebook()
        self.model_path = Path(settings.ADVISORY_MODEL_PATH)
        clear_model_cache()
        self.addCleanup(clear_model_cache)
        loaded = load_advisory_model(self.model_path)
        self.assertEqual(loaded.metadata["rulebook_id"], self.rulebook.rulebook_id)
        self.assertEqual(loaded.metadata["rulebook_version"], self.rulebook.version)
        self.assertTrue(loaded.metadata["model_version"])
        self.model_version = loaded.metadata["model_version"]

    def offense_from_rulebook(self, section: str) -> Offense:
        entry = self.rulebook.offense_for_section(section)
        return Offense.objects.create(
            handbook_section=entry.section,
            offense_name=entry.name,
            category=entry.category,
            severity=entry.severity,
        )

    def trace_of(self, result):
        return json.loads(result.sanction.rule_trace)

    def assert_model_advisory_matches_baseline(self, result, expected_class):
        recommendation = result.recommendation
        self.assertTrue(recommendation.available)
        self.assertIsNone(recommendation.reason)
        self.assertTrue(recommendation.in_validated_domain)
        self.assertEqual(recommendation.predicted_sanction, expected_class)
        self.assertEqual(recommendation.recommended_sanction, expected_class)
        self.assertEqual(recommendation.baseline_sanction, expected_class)
        self.assertFalse(recommendation.conflict)
        self.assertEqual(result.sanction.model_version, self.model_version)

        trace = self.trace_of(result)
        self.assertTrue(trace["available"])
        self.assertEqual(trace["model"]["version"], self.model_version)
        self.assertEqual(trace["model"]["rulebook_version"], self.rulebook.version)
        model_trace = trace["model"]["trace"]
        self.assertEqual(model_trace["prediction"], expected_class)
        self.assertEqual(model_trace["rulebook_version"], self.rulebook.version)
        self.assertTrue(model_trace["decision_path"])
        allowed_features = ("category=", "severity=", "recurrence", "year_level")
        self.assertTrue(
            all(entry["feature"].startswith(allowed_features) for entry in model_trace["decision_path"])
        )
        self.assertEqual(trace["recommendation"]["predicted_sanction"], expected_class)
        self.assertEqual(trace["recommendation"]["recommended_sanction"], expected_class)
        self.assertFalse(trace["recommendation"]["conflict_with_baseline"])
        self.assertEqual(trace["rulebook"]["baseline_sanction"], expected_class)
        return trace

    def test_tc_01_cd_minor_first_offense_is_warning_with_a_rulebook_trace(self):
        student = make_student(year_level=2)
        offense = self.offense_from_rulebook("§3.1.1")
        incident = make_incident(reporter=self.reporter, student=student, offense=offense)

        result = substantiate_incident(
            self.prefect, incident, model_path=self.model_path
        )

        self.assertEqual(result.violation.recurrence_count, 0)
        self.assertEqual(result.violation.year_level, 2)
        self.assertEqual(result.sanction.recommended_sanction, SanctionClass.WARNING)
        self.assertEqual(result.sanction.recommended_sanction, "WARNING")

        trace = self.assert_model_advisory_matches_baseline(result, "WARNING")
        self.assertEqual(
            trace["input"],
            {"category": "CD", "severity": "MINOR", "recurrence": 0, "year_level": 2},
        )
        self.assertEqual(trace["rulebook"]["baseline_sanction"], "WARNING")
        self.assertEqual(trace["rulebook"]["baseline_rule_id"], "R-MIN-0")
        self.assertEqual(trace["rulebook"]["baseline_section"], "§4.3.1")

        (rule,) = self.rulebook.matching_rules("CD", "MINOR", 0, 2)
        self.assertEqual((rule.rule_id, rule.section, rule.sanction_class), ("R-MIN-0", "§4.3.1", "WARNING"))
        self.assertNotIn("Good", json.dumps(trace))
        self.assertNotIn("Probation", json.dumps(trace))

    def suspension_baseline_result(self):
        student = make_student(year_level=2)
        offense = self.offense_from_rulebook("§3.1.1")
        for _ in range(3):
            make_violation(incident=make_incident(student=student, offense=offense))
        incident = make_incident(reporter=self.reporter, student=student, offense=offense)
        result = substantiate_incident(self.prefect, incident, model_path=self.model_path)
        self.assertEqual(result.sanction.recommended_sanction, SanctionClass.SUSPENSION)
        return result

    def test_tc_03_blank_off_baseline_justification_is_rejected_without_a_decision_or_audit(self):
        result = self.suspension_baseline_result()
        audit_before = AuditTrail.objects.count()

        for blank in ("", "   ", "\n\t "):
            with self.subTest(justification=blank), self.assertRaises(ValidationError):
                finalize_sanction(
                    self.prefect,
                    result.sanction,
                    final_sanction=SanctionClass.WARNING,
                    justification=blank,
                )
            result.sanction.refresh_from_db()
            self.assertEqual(result.sanction.status, SanctionStatus.RECOMMENDED)
            self.assertIsNone(result.sanction.final_sanction)
            self.assertIsNone(result.sanction.decided_by_id)
            self.assertIsNone(result.sanction.decided_at)
            self.assertIsNone(result.sanction.override_reason)
            self.assertEqual(AuditTrail.objects.count(), audit_before)

        self.assertFalse(
            AuditTrail.objects.filter(
                action__in=[AuditAction.DECISION_APPROVED, AuditAction.DECISION_OVERRIDDEN]
            ).exists()
        )

    def test_tc_04_suspension_to_warning_accepts_an_ordinary_written_reason(self):
        result = self.suspension_baseline_result()
        sanction = result.sanction
        reason = "First-time admission and restitution provided."

        finalize_sanction(
            self.prefect,
            sanction,
            final_sanction=SanctionClass.WARNING,
            justification=f"  {reason}\n",
        )

        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, SanctionClass.WARNING)
        self.assertEqual(sanction.override_reason, reason)
        self.assertEqual(sanction.decided_by, self.prefect)
        self.assertIsNotNone(sanction.decided_at)

        entry = AuditTrail.objects.get(action=AuditAction.DECISION_OVERRIDDEN)
        self.assertEqual(entry.performed_by, self.prefect)
        self.assertEqual((entry.entity_name, entry.record_id), ("Sanction", sanction.pk))
        self.assertFalse(AuditTrail.objects.filter(action=AuditAction.DECISION_APPROVED).exists())

    def test_tc_02_vandalism_major_recurrence_three_is_baseline_dismissal(self):
        student = make_student(year_level=2)
        offense = self.offense_from_rulebook("§3.3.2")
        for _ in range(3):
            make_violation(incident=make_incident(student=student, offense=offense))
        incident = make_incident(reporter=self.reporter, student=student, offense=offense)

        result = substantiate_incident(
            self.prefect, incident, model_path=self.model_path
        )

        self.assertEqual(result.violation.recurrence_count, 3)
        self.assertEqual(result.violation.year_level, 2)
        self.assertEqual(result.sanction.recommended_sanction, SanctionClass.DISMISSAL)
        self.assertEqual(result.sanction.recommended_sanction, "DISMISSAL")

        trace = self.assert_model_advisory_matches_baseline(result, "DISMISSAL")
        self.assertEqual(
            trace["input"],
            {"category": "PR", "severity": "MAJOR", "recurrence": 3, "year_level": 2},
        )
        self.assertEqual(trace["rulebook"]["baseline_sanction"], "DISMISSAL")
        self.assertEqual(trace["rulebook"]["baseline_rule_id"], "R-MAJ-2")
        self.assertEqual(trace["rulebook"]["baseline_section"], "§4.3.2")

        (rule,) = self.rulebook.matching_rules("PR", "MAJOR", 3, 2)
        self.assertEqual((rule.rule_id, rule.section, rule.sanction_class), ("R-MAJ-2", "§4.3.2", "DISMISSAL"))
        self.assertNotIn("Good", json.dumps(trace))
        self.assertNotIn("Probation", json.dumps(trace))
