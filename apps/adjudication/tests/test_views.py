import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Role
from adjudication.models import Sanction, SanctionStatus
from appeals.models import Appeal
from appeals.services import file_appeal
from audit.models import AuditAction, AuditTrail
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_student,
    make_user,
    make_violation,
)

PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"


class PrefectPortalTests(TestCase):
    def setUp(self):
        self.prefect = make_user(Role.PREFECT)
        self.client = Client()
        self.client.force_login(self.prefect)
        self.incident = make_incident(offense=make_offense(category="CD", severity="MINOR"))

    def test_only_prefects_reach_the_adjudication_desk(self):
        url = reverse("adjudication:home")
        self.assertEqual(Client().get(url).status_code, 302)
        for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                self.assertEqual(client.get(url).status_code, 403)

    def test_the_desk_and_case_pages_render_for_a_prefect(self):
        self.assertEqual(self.client.get(reverse("adjudication:home")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("adjudication:case_detail", args=[self.incident.pk])).status_code,
            200,
        )

    def test_substantiation_creates_a_recommendation_but_does_not_finalize(self):
        response = self.client.post(
            reverse("adjudication:substantiate", args=[self.incident.pk])
        )
        self.assertEqual(response.status_code, 302)
        sanction = Sanction.objects.get()
        self.assertEqual(sanction.status, SanctionStatus.RECOMMENDED)
        self.assertIsNone(sanction.final_sanction)
        detail = self.client.get(reverse("adjudication:sanction_detail", args=[sanction.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Decision Tree advisory")
        self.assertContains(detail, "experimental")

    def test_the_prefect_explicitly_finalizes_a_sanction(self):
        self.client.post(reverse("adjudication:substantiate", args=[self.incident.pk]))
        sanction = Sanction.objects.get()
        response = self.client.post(
            reverse("adjudication:finalize", args=[sanction.pk]),
            {"final_sanction": "WARNING"},
        )
        self.assertEqual(response.status_code, 302)
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.final_sanction, "WARNING")

    def test_an_override_through_the_form_records_its_written_reason(self):
        self.client.post(reverse("adjudication:substantiate", args=[self.incident.pk]))
        sanction = Sanction.objects.get()
        reason = "Voluntary admission before the investigation."
        response = self.client.post(
            reverse("adjudication:finalize", args=[sanction.pk]),
            {
                "final_sanction": "COMMUNITY_SERVICE",
                "service_activity": "Library",
                "justification": f"  {reason}  ",
            },
        )
        self.assertEqual(response.status_code, 302)
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, "COMMUNITY_SERVICE")
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(sanction.override_reason, reason)
        detail = self.client.get(reverse("adjudication:sanction_detail", args=[sanction.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Community Service")
        self.assertContains(detail, "Verified hours")

    def test_an_override_without_a_written_reason_is_refused_without_a_server_error(self):
        self.client.post(reverse("adjudication:substantiate", args=[self.incident.pk]))
        sanction = Sanction.objects.get()
        response = self.client.post(
            reverse("adjudication:finalize", args=[sanction.pk]),
            {
                "final_sanction": "COMMUNITY_SERVICE",
                "service_activity": "Library",
                "justification": "   \n\t ",
            },
        )
        self.assertEqual(response.status_code, 302)
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.RECOMMENDED)
        self.assertIsNone(sanction.final_sanction)
        self.assertIsNone(sanction.override_reason)
        self.assertFalse(
            AuditTrail.objects.filter(
                action__in=[AuditAction.DECISION_APPROVED, AuditAction.DECISION_OVERRIDDEN]
            ).exists()
        )

    def test_a_forged_post_without_csrf_is_refused(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.prefect)
        response = strict.post(reverse("adjudication:substantiate", args=[self.incident.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Sanction.objects.count(), 0)

    def test_the_finalize_form_marks_only_the_final_sanction_as_required(self):
        self.client.post(reverse("adjudication:substantiate", args=[self.incident.pk]))
        sanction = Sanction.objects.get()
        page = self.client.get(reverse("adjudication:sanction_detail", args=[sanction.pk])).content.decode()
        self.assertIn('Final sanction <span class="required-marker"', page)
        for label in (
            "Community Service activity (if chosen)",
            "Circumstances (optional context)",
            "Written reason for a departure",
        ):
            with self.subTest(label=label):
                self.assertNotIn(f'{label} <span class="required-marker"', page)
        self.assertIn('<span class="required-marker" aria-hidden="true">*</span> Required', page)


class AppealDocumentAccessTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.evidence_root = Path(tmp.name) / "evidence"
        override = override_settings(EVIDENCE_ROOT=self.evidence_root)
        override.enable()
        self.addCleanup(override.disable)

        self.prefect = make_user(Role.PREFECT)
        self.student = make_student()
        self.student_user = make_user(Role.STUDENT, student=self.student)
        offense = make_offense(category="CD", severity="MINOR")
        violation = make_violation(
            incident=make_incident(student=self.student, offense=offense)
        )
        self.sanction = make_finalized_sanction(violation=violation)
        self.appeal = file_appeal(
            self.student_user,
            self.sanction,
            reason="Please review with this proof.",
            document=SimpleUploadedFile("proof.pdf", PDF, content_type="application/pdf"),
        )
        self.url = reverse("adjudication:appeal_document", args=[self.appeal.pk])
        self.client.force_login(self.prefect)

    def test_an_authorized_prefect_downloads_the_exact_bytes_without_a_path_leak(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), PDF)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Content-Security-Policy"], "sandbox")
        self.assertNotIn(self.appeal.document_path, response["Content-Disposition"])

    def test_the_sanction_page_links_the_document_without_showing_the_path(self):
        page = self.client.get(
            reverse("adjudication:sanction_detail", args=[self.sanction.pk])
        ).content.decode()
        self.assertIn(
            reverse("adjudication:appeal_document", args=[self.appeal.pk]), page
        )
        self.assertNotIn(self.appeal.document_path, page)

    def test_a_missing_document_is_not_found(self):
        Appeal.objects.filter(pk=self.appeal.pk).update(document_path=None)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_only_prefects_may_download_the_document(self):
        self.assertEqual(Client().get(self.url).status_code, 302)
        for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                self.assertEqual(client.get(self.url).status_code, 403)
