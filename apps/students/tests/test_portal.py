import json
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from appeals.models import Appeal
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_sanction,
    make_student,
    make_user,
    make_violation,
)

PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"


class StudentPortalTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.evidence_root = Path(tmp.name) / "evidence"
        override = override_settings(EVIDENCE_ROOT=self.evidence_root)
        override.enable()
        self.addCleanup(override.disable)

        self.student = make_student(full_name="Owner Student", standing_status="PENDING_SANCTION")
        self.user = make_user(Role.STUDENT, student=self.student)
        self.other_student = make_student(full_name="Other Student")
        self.other_user = make_user(Role.STUDENT, student=self.other_student)

        own_offense = make_offense(offense_name="Own offense")
        own_violation = make_violation(
            incident=make_incident(student=self.student, offense=own_offense)
        )
        self.own_sanction = make_finalized_sanction(
            violation=own_violation, final_sanction="WARNING", decided_at=timezone.now()
        )
        other_offense = make_offense(offense_name="Other offense")
        other_violation = make_violation(
            incident=make_incident(student=self.other_student, offense=other_offense)
        )
        self.other_sanction = make_finalized_sanction(
            violation=other_violation, final_sanction="WARNING", decided_at=timezone.now()
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_the_student_sees_only_their_own_record(self):
        page = self.client.get(reverse("students:home")).content.decode()
        self.assertIn("Own offense", page)
        self.assertNotIn("Other offense", page)
        self.assertIn("Pending Sanction", page)

    def test_an_unfinalized_recommendation_is_not_shown_to_the_student(self):
        offense = make_offense(offense_name="Pending offense")
        violation = make_violation(
            incident=make_incident(student=self.student, offense=offense)
        )
        make_sanction(
            violation=violation,
            recommended_sanction="DISMISSAL",
            model_version="test-model-1",
            rule_trace=json.dumps(
                {
                    "recommendation": {"recommended_sanction": "DISMISSAL"},
                    "rulebook": {"baseline_sanction": "DISMISSAL"},
                    "model": {"trace": {"prediction": "DISMISSAL"}},
                }
            ),
        )
        page = self.client.get(reverse("students:home")).content.decode()
        self.assertIn("Decision pending", page)
        for leaked in ("DISMISSAL", "Dismissal", "baseline", "recommended_sanction", "model_version"):
            self.assertNotIn(leaked, page)

    def test_the_final_sanction_is_shown_after_the_prefect_finalizes(self):
        page = self.client.get(reverse("students:home")).content.decode()
        self.assertIn("Warning/Reprimand", page)
        self.assertNotIn("Decision pending", page)

    def test_a_student_cannot_open_the_prefect_sanction_view(self):
        response = self.client.get(
            reverse("adjudication:sanction_detail", args=[self.own_sanction.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_the_appeal_form_offers_an_optional_proof_upload(self):
        page = self.client.get(reverse("students:home")).content.decode()
        self.assertIn('enctype="multipart/form-data"', page)
        self.assertIn('name="document"', page)
        self.assertIn('type="file"', page)

    def test_a_student_files_an_appeal_with_a_proof_document(self):
        response = self.client.post(
            reverse("students:appeal_create", args=[self.own_sanction.pk]),
            {
                "reason": "Please review with this proof.",
                "document": SimpleUploadedFile(
                    "proof.pdf", PDF, content_type="application/pdf"
                ),
            },
        )
        self.assertEqual(response.status_code, 302)
        (appeal,) = Appeal.objects.all()
        self.assertRegex(appeal.document_path, r"^appeals/\d+/[0-9a-f]{32}\.pdf$")
        self.assertEqual((self.evidence_root / appeal.document_path).read_bytes(), PDF)
        page = self.client.get(reverse("students:home")).content.decode()
        self.assertNotIn(appeal.document_path, page)

    def test_an_invalid_proof_document_is_refused_without_creating_an_appeal(self):
        response = self.client.post(
            reverse("students:appeal_create", args=[self.own_sanction.pk]),
            {
                "reason": "Please review.",
                "document": SimpleUploadedFile(
                    "proof.jpg", b"<html>not a picture</html>", content_type="image/jpeg"
                ),
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "content does not match")
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual([p for p in self.evidence_root.rglob("*") if p.is_file()], [])

    @override_settings(EVIDENCE_MAX_FILE_BYTES=100)
    def test_an_oversized_proof_document_is_refused(self):
        response = self.client.post(
            reverse("students:appeal_create", args=[self.own_sanction.pk]),
            {
                "reason": "Please review.",
                "document": SimpleUploadedFile(
                    "proof.pdf", b"%PDF-" + b"\x00" * 200, content_type="application/pdf"
                ),
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "larger than")
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual([p for p in self.evidence_root.rglob("*") if p.is_file()], [])

    def test_community_service_progress_is_shown_on_the_students_own_record(self):
        offense = make_offense(offense_name="Service offense")
        violation = make_violation(
            incident=make_incident(student=self.student, offense=offense)
        )
        make_finalized_sanction(
            violation=violation,
            final_sanction="COMMUNITY_SERVICE",
            required_hours=15,
            service_activity="Library",
        )
        page = self.client.get(reverse("students:home")).content.decode()
        self.assertIn("0 of 15 verified hours", page)
        self.assertIn("Library", page)

    def test_another_students_sanction_cannot_be_appealed_through_this_portal(self):
        response = self.client.post(
            reverse("students:appeal_create", args=[self.other_sanction.pk]),
            {"reason": "Not mine."},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Appeal.objects.count(), 0)

    def test_a_student_files_their_one_appeal(self):
        response = self.client.post(
            reverse("students:appeal_create", args=[self.own_sanction.pk]),
            {"reason": "Please review the finding."},
        )
        self.assertEqual(response.status_code, 302)
        (appeal,) = Appeal.objects.all()
        self.assertEqual(appeal.sanction, self.own_sanction)

    def test_only_students_reach_the_portal(self):
        url = reverse("students:home")
        self.assertEqual(Client().get(url).status_code, 302)
        for role in (Role.REPORTER, Role.PREFECT, Role.CLEARANCE, Role.ADMIN):
            client = Client()
            client.force_login(make_user(role))
            with self.subTest(role=role):
                self.assertEqual(client.get(url).status_code, 403)
