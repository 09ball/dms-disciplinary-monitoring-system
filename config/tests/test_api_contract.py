import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse


class ApiContractTests(SimpleTestCase):
    def setUp(self):
        self.document = json.loads(
            (Path(settings.BASE_DIR) / "docs" / "openapi.json").read_text(encoding="utf-8")
        )

    def test_the_contract_is_openapi_3_and_lists_every_d3_path(self):
        self.assertTrue(self.document["openapi"].startswith("3.0"))
        for path in (
            "/api/incidents",
            "/api/incidents/{incident_id}",
            "/api/sanctions/evaluate",
            "/api/sanctions/confirm",
            "/api/clearance/{student_id}",
            "/api/appeals",
        ):
            with self.subTest(path=path):
                self.assertIn(path, self.document["paths"])

    def test_authentication_is_session_cookie_plus_csrf_not_jwt(self):
        text = json.dumps(self.document).lower()
        self.assertIn("adr 0001", text)
        self.assertIn("csrf", text)
        self.assertIn("sessionid", text)
        self.assertIn("jwt", text)
        for scheme in self.document["components"]["securitySchemes"].values():
            self.assertNotEqual(scheme.get("type"), "http")
            self.assertNotEqual(scheme.get("scheme"), "bearer")
        scheme = self.document["components"]["securitySchemes"]["sessionCookie"]
        self.assertEqual((scheme["type"], scheme["in"], scheme["name"]), ("apiKey", "cookie", "sessionid"))

    def test_url_names_reverse_to_the_documented_paths(self):
        self.assertEqual(reverse("api_incident_create"), "/api/incidents")
        self.assertEqual(reverse("api_incident_detail", args=[7]), "/api/incidents/7")
        self.assertEqual(reverse("api_sanction_evaluate"), "/api/sanctions/evaluate")
        self.assertEqual(reverse("api_sanction_confirm"), "/api/sanctions/confirm")
        self.assertEqual(
            reverse("api_clearance_standing", args=["HSU-2030-0001"]),
            "/api/clearance/HSU-2030-0001",
        )
        self.assertEqual(reverse("api_appeal_create"), "/api/appeals")

    def test_clearance_response_documents_the_d5_status_key_only(self):
        schema = self.document["paths"]["/api/clearance/{student_id}"]["get"]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        self.assertEqual(schema["required"], ["status"])
        self.assertEqual(set(schema["properties"]), {"status"})
        self.assertEqual(schema["properties"]["status"]["enum"], ["CLEARED", "PENDING_SANCTION"])
