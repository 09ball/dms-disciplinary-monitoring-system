import json
import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from appeals.models import Appeal, AppealStatus
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_student,
    make_user,
    make_violation,
)

PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"


class AppealApiTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.evidence_root = Path(tmp.name) / "evidence"
        override = override_settings(EVIDENCE_ROOT=self.evidence_root)
        override.enable()
        self.addCleanup(override.disable)

        self.student = make_student()
        self.user = make_user(Role.STUDENT, student=self.student)
        self.offense = make_offense(category="CD", severity="MINOR")
        self.violation = make_violation(
            incident=make_incident(student=self.student, offense=self.offense)
        )
        self.sanction = make_finalized_sanction(violation=self.violation)
        self.client.force_login(self.user)
        self.url = reverse("api_appeal_create")

    def document(self, name="proof.pdf", content=PDF, content_type="application/pdf"):
        return SimpleUploadedFile(name, content, content_type=content_type)

    def stored_files(self):
        return [p for p in self.evidence_root.rglob("*") if p.is_file()]

    def test_anonymous_and_other_roles_get_json_401_or_403(self):
        self.assertEqual(Client().post(self.url, {"sanction_id": self.sanction.pk, "reason": "x"}).status_code, 401)
        for role in (Role.REPORTER, Role.PREFECT, Role.CLEARANCE, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                response = client.post(self.url, {"sanction_id": self.sanction.pk, "reason": "x"})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(Appeal.objects.count(), 0)

    def test_a_student_files_the_own_appeal_with_a_proof_document(self):
        response = self.client.post(
            self.url,
            {
                "sanction_id": self.sanction.pk,
                "reason": "Please review the finding.",
                "document": self.document(),
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response["Content-Type"], "application/json")
        (appeal,) = Appeal.objects.all()
        self.assertEqual(
            response.json(), {"appeal_id": appeal.pk, "status": AppealStatus.PENDING}
        )
        self.assertRegex(appeal.document_path, r"^appeals/\d+/[0-9a-f]{32}\.pdf$")
        self.assertEqual((self.evidence_root / appeal.document_path).read_bytes(), PDF)
        payload = response.content.decode()
        self.assertNotIn("appeals/", payload)
        self.assertNotIn(str(self.evidence_root), payload)

    def test_a_json_request_can_file_without_a_document(self):
        response = self.client.post(
            self.url,
            data=json.dumps({"sanction_id": self.sanction.pk, "reason": "Please review."}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        (appeal,) = Appeal.objects.all()
        self.assertIsNone(appeal.document_path)

    def test_a_blank_reason_is_a_400_with_a_field_error(self):
        response = self.client.post(
            self.url, {"sanction_id": self.sanction.pk, "reason": "   "}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["errors"]["reason"], ["An appeal needs a written reason."])
        self.assertEqual(Appeal.objects.count(), 0)

    def test_an_invalid_document_is_a_400_and_creates_nothing(self):
        response = self.client.post(
            self.url,
            {
                "sanction_id": self.sanction.pk,
                "reason": "Please review.",
                "document": SimpleUploadedFile(
                    "proof.jpg", b"<html>not a picture</html>", content_type="image/jpeg"
                ),
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("document", response.json()["errors"])
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_more_than_one_document_is_refused(self):
        response = self.client.post(
            self.url,
            {
                "sanction_id": self.sanction.pk,
                "reason": "Please review.",
                "document": [self.document("one.pdf"), self.document("two.pdf")],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["errors"]["document"], ["Attach at most one proof document."])
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    @override_settings(EVIDENCE_MAX_FILE_BYTES=100)
    def test_an_oversized_document_is_a_400(self):
        response = self.client.post(
            self.url,
            {
                "sanction_id": self.sanction.pk,
                "reason": "Please review.",
                "document": self.document(content=b"%PDF-" + b"\x00" * 200),
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("document", response.json()["errors"])
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_another_students_sanction_is_not_found(self):
        other_student = make_student()
        other_violation = make_violation(
            incident=make_incident(student=other_student)
        )
        other_sanction = make_finalized_sanction(violation=other_violation)
        response = self.client.post(
            self.url,
            {"sanction_id": other_sanction.pk, "reason": "Not mine."},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Appeal.objects.count(), 0)

    def test_the_one_appeal_and_deadline_policies_are_preserved(self):
        first = self.client.post(
            self.url, {"sanction_id": self.sanction.pk, "reason": "First."}
        )
        self.assertEqual(first.status_code, 201)
        second = self.client.post(
            self.url, {"sanction_id": self.sanction.pk, "reason": "Second."}
        )
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Appeal.objects.count(), 1)

        late_violation = make_violation(
            incident=make_incident(student=self.student)
        )
        late_sanction = make_finalized_sanction(
            violation=late_violation,
            decided_at=timezone.now() - timedelta(days=11),
        )
        late = self.client.post(
            self.url, {"sanction_id": late_sanction.pk, "reason": "Late."}
        )
        self.assertEqual(late.status_code, 400)
        self.assertEqual(Appeal.objects.count(), 1)

    def test_missing_or_invalid_sanction_id_is_a_400(self):
        for data in ({}, {"sanction_id": "not-a-number"}, {"sanction_id": True}):
            with self.subTest(data=data):
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())

    def test_a_forged_post_without_a_csrf_token_is_refused(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        response = strict.post(
            self.url, {"sanction_id": self.sanction.pk, "reason": "Forged."}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Appeal.objects.count(), 0)
