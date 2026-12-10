import json
import tempfile
from pathlib import Path

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Role
from adjudication.advisory import clear_model_cache, train_advisory_model
from adjudication.models import Sanction, SanctionStatus, Violation
from audit.models import AuditAction, AuditTrail
from incidents.models import IncidentReport, IncidentStatus
from testsupport.factories import make_incident, make_offense, make_user, make_violation


class SanctionApiTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model_path = Path(tmp.name) / "model.joblib"
        clear_model_cache()
        train_advisory_model(self.model_path)
        self.addCleanup(clear_model_cache)
        override = override_settings(ADVISORY_MODEL_PATH=self.model_path)
        override.enable()
        self.addCleanup(override.disable)

        self.prefect = make_user(Role.PREFECT)
        self.offense = make_offense(category="CD", severity="MINOR")
        self.incident = make_incident(offense=self.offense)
        self.client.force_login(self.prefect)
        self.evaluate_url = reverse("api_sanction_evaluate")
        self.confirm_url = reverse("api_sanction_confirm")

    def post_json(self, url, data, client=None):
        return (client or self.client).post(
            url, data=json.dumps(data), content_type="application/json"
        )

    def assert_no_confidence(self, value):
        if isinstance(value, dict):
            self.assertNotIn("confidence", value)
            for item in value.values():
                self.assert_no_confidence(item)
        elif isinstance(value, list):
            for item in value:
                self.assert_no_confidence(item)

    def evaluate(self, **overrides):
        data = {"incident_id": self.incident.pk}
        data.update(overrides)
        return self.post_json(self.evaluate_url, data)

    def substantiate(self):
        response = self.client.post(
            reverse("adjudication:substantiate", args=[self.incident.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.incident.refresh_from_db()
        return Sanction.objects.get(violation__incident=self.incident)

    def test_anonymous_and_other_roles_get_json_401_or_403(self):
        for url in (self.evaluate_url, self.confirm_url):
            self.assertEqual(
                Client().post(url, data=json.dumps({}), content_type="application/json").status_code,
                401,
            )
            for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
                client = Client()
                client.force_login(make_user(role))
                with self.subTest(url=url, role=role):
                    response = client.post(
                        url, data=json.dumps({}), content_type="application/json"
                    )
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(Sanction.objects.count(), 0)

    def test_evaluate_returns_the_advisory_created_by_substantiation_without_confidence(self):
        sanction = self.substantiate()
        response = self.evaluate()

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["incident_id"], self.incident.pk)
        self.assertEqual(body["sanction_id"], sanction.pk)
        self.assertEqual(body["status"], SanctionStatus.RECOMMENDED)
        self.assertEqual(body["recommended_sanction"], "WARNING")
        self.assertEqual(body["rule_trace"]["rulebook"]["baseline_sanction"], "WARNING")
        self.assertIn("decision_path", body["rule_trace"]["model"]["trace"])
        self.assert_no_confidence(body)
        self.assertNotIn("confidence", response.content.decode())

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.SUBSTANTIATED)
        self.assertEqual(Violation.objects.count(), 1)
        self.assertEqual(Sanction.objects.count(), 1)
        self.assertEqual(sanction.status, SanctionStatus.RECOMMENDED)
        self.assertIsNone(sanction.final_sanction)
        persisted_trace = json.loads(sanction.rule_trace)
        self.assertNotIn("confidence", persisted_trace["model"]["trace"])

    def test_a_legacy_trace_confidence_is_not_returned(self):
        sanction = self.substantiate()
        sanction_id = sanction.pk
        trace = json.loads(sanction.rule_trace)
        trace["model"]["trace"]["confidence"] = 0.99
        Sanction.objects.filter(pk=sanction.pk).update(rule_trace=json.dumps(trace))

        response = self.evaluate()
        self.assertEqual(response.status_code, 200)
        self.assert_no_confidence(response.json())
        self.assertNotIn("confidence", response.content.decode())
        page = self.client.get(
            reverse("adjudication:sanction_detail", args=[sanction_id])
        ).content.decode()
        self.assertNotIn("confidence", page)

    def test_evaluate_is_idempotent_and_never_writes_or_finalizes(self):
        sanction = self.substantiate()
        audit_count = AuditTrail.objects.count()

        first = self.evaluate()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["sanction_id"], sanction.pk)

        second = self.evaluate()
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(Violation.objects.count(), 1)
        self.assertEqual(Sanction.objects.count(), 1)
        self.assertEqual(AuditTrail.objects.count(), audit_count)
        self.assertEqual(Sanction.objects.get().status, SanctionStatus.RECOMMENDED)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.SUBSTANTIATED)

    def test_evaluate_of_an_under_review_incident_is_409_and_writes_nothing(self):
        audit_count = AuditTrail.objects.count()

        response = self.evaluate()
        self.assertEqual(response.status_code, 409)
        self.assertIn("error", response.json())

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.UNDER_REVIEW)
        self.assertEqual(Violation.objects.count(), 0)
        self.assertEqual(Sanction.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), audit_count)

    def test_evaluate_rejects_a_not_substantiated_incident(self):
        self.client.post(reverse("adjudication:not_substantiate", args=[self.incident.pk]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.NOT_SUBSTANTIATED)
        audit_count = AuditTrail.objects.count()

        response = self.evaluate()
        self.assertEqual(response.status_code, 409)
        self.assertIn("error", response.json())
        self.assertEqual(Violation.objects.count(), 0)
        self.assertEqual(Sanction.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), audit_count)

    def test_evaluate_409_when_a_substantiated_incident_has_no_persisted_records(self):
        IncidentReport.objects.filter(pk=self.incident.pk).update(
            status=IncidentStatus.SUBSTANTIATED
        )
        audit_count = AuditTrail.objects.count()

        response = self.evaluate()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Violation.objects.count(), 0)
        self.assertEqual(Sanction.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), audit_count)

    def test_evaluate_409_when_the_persisted_violation_has_no_advisory(self):
        IncidentReport.objects.filter(pk=self.incident.pk).update(
            status=IncidentStatus.SUBSTANTIATED
        )
        make_violation(incident=self.incident)
        audit_count = AuditTrail.objects.count()

        response = self.evaluate()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Sanction.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), audit_count)

    def test_evaluate_rejects_a_missing_or_malformed_incident(self):
        self.assertEqual(
            self.post_json(self.evaluate_url, {"incident_id": 999999}).status_code, 404
        )
        self.assertEqual(
            self.post_json(self.evaluate_url, {"incident_id": "nope"}).status_code, 400
        )
        self.assertEqual(self.post_json(self.evaluate_url, {}).status_code, 400)

    def test_confirm_finalizes_through_the_existing_service(self):
        sanction_id = self.substantiate().pk
        response = self.post_json(
            self.confirm_url,
            {"sanction_id": sanction_id, "final_sanction": "WARNING"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "sanction_id": sanction_id,
                "status": SanctionStatus.FINALIZED,
                "final_sanction": "WARNING",
            },
        )
        sanction = Sanction.objects.get()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, "WARNING")
        self.assertEqual(AuditTrail.objects.get(action=AuditAction.DECISION_APPROVED).performed_by, self.prefect)

    def test_confirm_requires_a_written_reason_for_a_departure(self):
        sanction_id = self.substantiate().pk

        for blank in ("", "   \n\t "):
            with self.subTest(justification=blank):
                response = self.post_json(
                    self.confirm_url,
                    {
                        "sanction_id": sanction_id,
                        "final_sanction": "COMMUNITY_SERVICE",
                        "service_activity": "Library",
                        "justification": blank,
                    },
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("written reason", response.json()["error"])

        sanction = Sanction.objects.get()
        self.assertEqual(sanction.status, SanctionStatus.RECOMMENDED)
        self.assertIsNone(sanction.final_sanction)
        self.assertIsNone(sanction.override_reason)
        self.assertFalse(
            AuditTrail.objects.filter(
                action__in=[AuditAction.DECISION_APPROVED, AuditAction.DECISION_OVERRIDDEN]
            ).exists()
        )

    def test_confirm_accepts_an_ordinary_written_reason_for_a_departure(self):
        sanction_id = self.substantiate().pk
        reason = "Voluntary admission before the investigation."

        response = self.post_json(
            self.confirm_url,
            {
                "sanction_id": sanction_id,
                "final_sanction": "COMMUNITY_SERVICE",
                "justification": f"  {reason}  ",
                "service_activity": "Library",
            },
        )
        self.assertEqual(response.status_code, 200)
        sanction = Sanction.objects.get()
        self.assertEqual(sanction.final_sanction, "COMMUNITY_SERVICE")
        self.assertEqual(sanction.required_hours, 15)
        self.assertEqual(sanction.service_activity, "Library")
        self.assertEqual(sanction.override_reason, reason)
        entry = AuditTrail.objects.get(action=AuditAction.DECISION_OVERRIDDEN)
        self.assertEqual(entry.performed_by, self.prefect)
        self.assertEqual((entry.entity_name, entry.record_id), ("Sanction", sanction.pk))

    def test_confirm_rejects_missing_fields_and_a_second_finalization(self):
        self.assertEqual(
            self.post_json(self.confirm_url, {"sanction_id": 1}).status_code, 400
        )
        self.assertEqual(
            self.post_json(self.confirm_url, {"final_sanction": "WARNING"}).status_code, 400
        )
        self.assertEqual(
            self.post_json(self.confirm_url, {"sanction_id": 999999, "final_sanction": "WARNING"}).status_code,
            404,
        )

        sanction_id = self.substantiate().pk
        first = self.post_json(
            self.confirm_url, {"sanction_id": sanction_id, "final_sanction": "WARNING"}
        )
        self.assertEqual(first.status_code, 200)
        second = self.post_json(
            self.confirm_url, {"sanction_id": sanction_id, "final_sanction": "WARNING"}
        )
        self.assertEqual(second.status_code, 409)

    def test_the_prefect_still_sees_the_advisory_and_trace_without_confidence(self):
        sanction_id = self.substantiate().pk
        page = self.client.get(
            reverse("adjudication:sanction_detail", args=[sanction_id])
        ).content.decode()
        self.assertIn("Decision Tree advisory", page)
        self.assertIn("Rulebook baseline", page)
        self.assertIn("Decision path", page)
        self.assertNotIn("Leaf confidence", page)
        self.assertNotIn("confidence", page)

    def test_a_forged_post_without_a_csrf_token_is_refused(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.prefect)
        for url, data in (
            (self.evaluate_url, {"incident_id": self.incident.pk}),
            (self.confirm_url, {"sanction_id": 1, "final_sanction": "WARNING"}),
        ):
            with self.subTest(url=url):
                response = strict.post(
                    url, data=json.dumps(data), content_type="application/json"
                )
                self.assertEqual(response.status_code, 403)
        self.assertEqual(Sanction.objects.count(), 0)
