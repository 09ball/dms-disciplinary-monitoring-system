import json
import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditTrail
from incidents.models import IncidentReport
from students.models import Student
from testsupport.factories import make_incident, make_offense, make_user

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"

SIS_DATA = {
    "students": [
        {"student_number": "HSU-2030-0001", "full_name": "Alex Sample", "program": "BS Testing", "year_level": 3, "enrolled": True},
        {"student_number": "HSU-2030-0002", "full_name": "Sam Leave", "program": "BS Testing", "year_level": 2, "enrolled": False},
    ]
}


class PortalTestCase(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sis_file = Path(tmp.name) / "students.json"
        sis_file.write_text(json.dumps(SIS_DATA))
        self.evidence_root = Path(tmp.name) / "evidence"
        override = override_settings(EVIDENCE_ROOT=self.evidence_root, SIS_SIMULATED_DATA=sis_file)
        override.enable()
        self.addCleanup(override.disable)

        self.reporter = make_user(Role.REPORTER)
        self.offense = make_offense(handbook_section="§3.1.1", offense_name="Dress code", category="CD", severity="MINOR")
        self.client.force_login(self.reporter)

    def form_data(self, **overrides):
        values = {
            "student_number": "HSU-2030-0001",
            "offense": self.offense.pk,
            "incident_datetime": (timezone.localtime() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"),
            "location": "Main gate",
            "description": "No ID worn.",
        }
        values.update(overrides)
        return values

    def post_report(self, client=None, files=(), url=None, **overrides):
        data = self.form_data(**overrides)
        if files:
            data["evidence"] = list(files)
        return (client or self.client).post(url or reverse("incidents:incident_create"), data)


def jpeg(name="photo.jpg"):
    return SimpleUploadedFile(name, JPEG, content_type="image/jpeg")


class RoleBasedAccessTests(PortalTestCase):

    def urls(self):
        incident = make_incident(reporter=self.reporter)
        return [
            reverse("incidents:reporter_home"),
            reverse("incidents:student_lookup"),
            reverse("incidents:incident_create"),
            reverse("incidents:incident_detail", args=[incident.pk]),
        ]

    def test_anonymous_visitors_are_sent_to_sign_in(self):
        client = Client()
        for url in self.urls():
            with self.subTest(url=url):
                response = client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith(reverse("accounts:login")))

    def test_every_other_role_is_refused(self):
        for role in (Role.STUDENT, Role.PREFECT, Role.CLEARANCE, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            for url in self.urls():
                with self.subTest(role=role, url=url):
                    self.assertEqual(client.get(url).status_code, 403)

    def test_a_reporter_can_open_every_page(self):
        for url in self.urls():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_the_api_answers_401_to_anonymous_and_403_to_other_roles_with_json(self):
        url = reverse("api_incident_create")
        response = Client().post(url, self.form_data())
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response["Content-Type"], "application/json")
        for role in (Role.STUDENT, Role.PREFECT, Role.CLEARANCE, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                self.assertEqual(client.post(url, self.form_data()).status_code, 403)
        self.assertEqual(IncidentReport.objects.count(), 0)

    def test_the_api_only_accepts_post(self):
        self.assertEqual(self.client.get(reverse("api_incident_create")).status_code, 405)

    def test_a_forged_post_without_a_csrf_token_is_refused(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.reporter)
        self.assertEqual(self.post_report(client=strict).status_code, 403)
        self.assertEqual(self.post_report(client=strict, url=reverse("api_incident_create")).status_code, 403)
        self.assertEqual(IncidentReport.objects.count(), 0)


class OwnReportsOnlyTests(PortalTestCase):
    def setUp(self):
        super().setUp()
        self.other = make_user(Role.REPORTER)
        self.mine = make_incident(reporter=self.reporter, location="My location")
        self.theirs = make_incident(reporter=self.other, location="Their location")

    def test_the_dashboard_lists_only_my_reports(self):
        page = self.client.get(reverse("incidents:reporter_home")).content.decode()
        self.assertIn("My location", page)
        self.assertNotIn("Their location", page)

    def test_another_reporters_report_and_evidence_do_not_exist_for_me(self):
        self.assertEqual(self.client.get(reverse("incidents:incident_detail", args=[self.theirs.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("incidents:evidence_download", args=[self.theirs.pk, 0])).status_code, 404)


class StudentLookupTests(PortalTestCase):
    def lookup(self, number):
        return self.client.get(reverse("incidents:student_lookup"), {"student_number": number})

    def test_an_enrolled_student_is_shown_with_identity_details_and_a_way_to_report(self):
        page = self.lookup("hsu-2030-0001").content.decode()
        self.assertIn("Alex Sample", page)
        self.assertIn("BS Testing", page)
        self.assertIn("Year 3", page)
        self.assertIn(reverse("incidents:incident_create") + "?student_number=HSU-2030-0001", page)

    def test_looking_a_student_up_stores_nothing(self):
        self.lookup("HSU-2030-0001")
        self.assertEqual(Student.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_unknown_and_not_enrolled_students_get_the_same_answer(self):
        for number in ("HSU-2030-9999", "HSU-2030-0002", "bad number!"):
            page = self.lookup(number).content.decode()
            with self.subTest(number=number):
                self.assertIn("No enrolled student found with that number.", page)
                self.assertNotIn("Sam Leave", page)

    def test_a_missing_sis_is_explained(self):
        with override_settings(SIS_SIMULATED_DATA=self.evidence_root / "absent.json"):
            self.assertIn("not available", self.lookup("HSU-2030-0001").content.decode())

    def test_a_reporter_sees_no_disciplinary_history_or_standing(self):
        page = self.lookup("HSU-2030-0001").content.decode().lower()
        for word in ("sanction", "standing", "history", "record of"):
            self.assertNotIn(word, page)


class IncidentFormTests(PortalTestCase):
    def test_the_form_renders_the_upload_limits_for_the_script_and_prefills_the_student(self):
        page = self.client.get(reverse("incidents:incident_create"), {"student_number": "HSU-2030-0001"}).content.decode()
        self.assertIn('data-max-files="5"', page)
        self.assertIn(f'data-max-file-bytes="{5 * 1024 * 1024}"', page)
        self.assertIn(f'data-max-total-bytes="{25 * 1024 * 1024}"', page)
        self.assertIn('data-allowed-types="image/jpeg,image/png,application/pdf"', page)
        self.assertIn('value="HSU-2030-0001"', page)
        self.assertIn('name="evidence"', page)
        self.assertIn(reverse("api_incident_create"), page)

    def test_the_offense_list_is_the_loaded_catalog_grouped_by_category(self):
        page = self.client.get(reverse("incidents:incident_create")).content.decode()
        self.assertIn("Conduct &amp; Decorum", page)
        self.assertIn("Dress code", page)

    def test_required_fields_are_marked_and_the_optional_evidence_field_is_not(self):
        page = self.client.get(reverse("incidents:incident_create")).content.decode()
        for label in ("Student number", "Offense", "When it happened", "Where", "What happened"):
            with self.subTest(label=label):
                self.assertIn(f'{label} <span class="required-marker"', page)
        self.assertNotIn('Evidence (optional) <span class="required-marker"', page)
        self.assertIn('<span class="required-marker" aria-hidden="true">*</span> Required', page)


class SubmitReportThroughThePortalTests(PortalTestCase):
    def test_a_valid_report_with_evidence_is_filed_and_shown(self):
        response = self.post_report(files=[jpeg("a.jpg"), SimpleUploadedFile("r.pdf", PDF, content_type="application/pdf")])

        incident = IncidentReport.objects.get()
        self.assertRedirects(response, reverse("incidents:incident_detail", args=[incident.pk]))
        self.assertEqual((incident.reported_by, incident.status), (self.reporter, "UNDER_REVIEW"))
        self.assertEqual(incident.student.full_name, "Alex Sample")
        self.assertEqual(len(incident.evidence_paths), 2)

        page = self.client.get(response["Location"]).content.decode()
        self.assertIn("Alex Sample", page)
        self.assertIn("Under review", page)
        self.assertIn(reverse("incidents:evidence_download", args=[incident.pk, 0]), page)

    def test_the_audit_trail_names_the_signed_in_reporter(self):
        self.post_report()
        (entry,) = AuditTrail.objects.all()
        self.assertEqual((entry.performed_by, entry.action), (self.reporter, "INCIDENT_SUBMITTED"))

    def test_an_unknown_student_brings_the_form_back_with_the_error_and_my_input(self):
        response = self.post_report(student_number="HSU-2030-9999", location="Library steps")
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn("No enrolled student found with that number.", page)
        self.assertIn("Library steps", page)
        self.assertEqual(IncidentReport.objects.count(), 0)

    def test_a_fake_image_is_refused_with_a_reason(self):
        fake = SimpleUploadedFile("evil.jpg", b"<html>x</html>", content_type="image/jpeg")
        response = self.post_report(files=[fake])
        self.assertContains(response, "content does not match its file type")
        self.assertEqual(IncidentReport.objects.count(), 0)

    def test_every_field_error_is_shown_together(self):
        response = self.post_report(student_number="HSU-2030-9999", location="", description="")
        page = response.content.decode()
        self.assertIn("No enrolled student found", page)
        self.assertEqual(page.count("This field is required."), 2)


class EvidenceDownloadTests(PortalTestCase):
    def setUp(self):
        super().setUp()
        self.post_report(files=[jpeg("a.jpg"), SimpleUploadedFile("r.pdf", PDF, content_type="application/pdf")])
        self.incident = IncidentReport.objects.get()

    def get(self, index):
        return self.client.get(reverse("incidents:evidence_download", args=[self.incident.pk, index]))

    def test_the_owner_downloads_the_exact_bytes_as_an_attachment_with_safe_headers(self):
        response = self.get(0)
        self.assertEqual(b"".join(response.streaming_content), JPEG)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Content-Security-Policy"], "sandbox")
        second = self.get(1)
        self.assertEqual((b"".join(second.streaming_content), second["Content-Type"]), (PDF, "application/pdf"))

    def test_an_index_that_does_not_exist_is_not_found(self):
        for index in (2, 99):
            self.assertEqual(self.get(index).status_code, 404)

    def test_a_file_missing_from_disk_is_not_found_not_an_error_page(self):
        for path in self.evidence_root.rglob("*.jpg"):
            path.unlink()
        self.assertEqual(self.get(0).status_code, 404)


class SubmitReportThroughTheApiTests(PortalTestCase):
    url = property(lambda self: reverse("api_incident_create"))

    def test_a_valid_report_returns_201_with_the_new_incident(self):
        response = self.post_report(files=[jpeg()], url=self.url)

        incident = IncidentReport.objects.get()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(
            response.json(),
            {"incident_id": incident.pk, "status": "UNDER_REVIEW", "detail_url": reverse("incidents:incident_detail", args=[incident.pk])},
        )
        self.assertEqual(len(incident.evidence_paths), 1)

    def test_problems_come_back_as_400_with_errors_by_field(self):
        fake = SimpleUploadedFile("evil.jpg", b"MZ", content_type="image/jpeg")
        response = self.post_report(files=[fake], url=self.url, student_number="HSU-2030-9999", location="")

        self.assertEqual(response.status_code, 400)
        errors = response.json()["errors"]
        self.assertEqual(set(errors), {"student_number", "location", "evidence"})
        self.assertEqual(errors["student_number"], ["No enrolled student found with that number."])
        self.assertEqual(IncidentReport.objects.count(), 0)

    def test_more_than_five_files_get_the_friendly_json_answer_not_a_bare_400(self):
        for count in (6, 12, 101):
            with self.subTest(files=count):
                response = self.post_report(files=[jpeg(f"f{i}.jpg") for i in range(count)], url=self.url)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["errors"]["evidence"], ["Attach at most 5 files."])
        self.assertEqual(IncidentReport.objects.count(), 0)


class ShippedSimulatedSisTests(TestCase):

    def test_a_shipped_student_can_be_looked_up_and_the_not_enrolled_one_cannot(self):
        client = Client()
        client.force_login(make_user(Role.REPORTER))
        found = client.get(reverse("incidents:student_lookup"), {"student_number": "HSU-2026-0001"})
        self.assertContains(found, "Lara Mendoza")
        missing = client.get(reverse("incidents:student_lookup"), {"student_number": "HSU-2024-0099"})
        self.assertContains(missing, "No enrolled student found with that number.")
        self.assertNotContains(missing, "Carla Reyes")


class IncidentFormTemplateContractTests(PortalTestCase):

    def test_the_form_offers_every_hook_the_script_uses(self):
        page = self.client.get(reverse("incidents:incident_create")).content.decode()
        for hook in (
            'id="incident-form"', 'data-api-url="', 'data-max-files="', 'data-max-file-bytes="',
            'data-max-total-bytes="', 'data-allowed-types="', 'data-allowed-extensions="',
            'name="csrfmiddlewaretoken"', 'id="form-errors"', 'id="evidence-client-errors"',
            'type="file"', 'type="submit"',
        ):
            self.assertIn(hook, page, hook)
        for field in ("student_number", "offense", "incident_datetime", "location", "description", "evidence"):
            self.assertIn(f'data-error-for="{field}"', page, field)


class RequestSizeGuardTests(PortalTestCase):

    TOO_BIG = str(27 * 1024 * 1024)

    def strict_client(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.reporter)
        return client

    def test_an_oversized_form_post_is_refused_before_the_csrf_check_can_read_it(self):
        response = self.strict_client().post(
            reverse("incidents:incident_create"), self.form_data(), CONTENT_LENGTH=self.TOO_BIG
        )
        self.assertEqual(response.status_code, 413)

    def test_the_guard_covers_every_endpoint_not_only_uploads(self):
        response = Client(enforce_csrf_checks=True).post(
            reverse("accounts:login"), {"username": "x", "password": "y"}, CONTENT_LENGTH=self.TOO_BIG
        )
        self.assertEqual(response.status_code, 413)

    def test_the_api_answers_with_json(self):
        response = self.strict_client().post(reverse("api_incident_create"), self.form_data(), CONTENT_LENGTH=self.TOO_BIG)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response["Content-Type"], "application/json")

    def test_a_request_exactly_at_the_limit_is_not_refused_by_the_guard(self):
        limit = str(26 * 1024 * 1024)
        response = self.strict_client().post(reverse("incidents:incident_create"), self.form_data(), CONTENT_LENGTH=limit)
        self.assertEqual(response.status_code, 403)

    def test_a_malformed_content_length_is_a_bad_request(self):
        response = self.strict_client().post(reverse("incidents:incident_create"), self.form_data(), CONTENT_LENGTH="lots")
        self.assertEqual(response.status_code, 400)
