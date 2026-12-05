import json
import tempfile
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.signals import post_save
from django.test import TestCase, override_settings

from accounts.models import AccountStatus, Role
from audit.models import AuditTrail
from incidents.evidence import EvidenceStore
from incidents.models import IncidentReport
from incidents.services import IncidentData, SubmissionRejected, submit_incident_report
from incidents.signals import incident_reported
from students.models import Student
from testsupport.factories import make_offense, make_user
from testsupport.sis import FakeSIS

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"
NOW = datetime(2030, 3, 4, 10, 30, tzinfo=dt_timezone.utc)


def jpeg(name="photo.jpg"):
    return SimpleUploadedFile(name, JPEG, content_type="image/jpeg")


class SubmissionTestCase(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        override = override_settings(EVIDENCE_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)

        self.reporter = make_user(Role.REPORTER)
        self.offense = make_offense()
        self.sis = FakeSIS().add("HSU-2030-0001", full_name="Alex Sample", program="BS Testing", year_level=3)

    def data(self, **overrides):
        values = {
            "student_number": "HSU-2030-0001",
            "offense": self.offense,
            "incident_datetime": NOW - timedelta(hours=3),
            "location": "Main gate",
            "description": "Seen entering without an ID.",
        }
        values.update(overrides)
        return IncidentData(**values)

    def submit(self, files=(), **kwargs):
        kwargs.setdefault("sis", self.sis)
        kwargs.setdefault("now", NOW)
        return submit_incident_report(self.reporter, self.data(**kwargs.pop("data", {})), files, **kwargs)

    def assert_nothing_persisted(self):
        self.assertEqual(IncidentReport.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), 0)
        self.assertEqual(list(self.root.rglob("*.*")), [])


class SuccessfulSubmissionTests(SubmissionTestCase):
    def test_a_report_is_stored_under_review_for_the_validated_student(self):
        incident = self.submit()

        incident.refresh_from_db()
        self.assertEqual(incident.status, "UNDER_REVIEW")
        self.assertEqual(incident.reported_by, self.reporter)
        self.assertEqual(incident.student.student_number, "HSU-2030-0001")
        self.assertEqual(incident.student.full_name, "Alex Sample")
        self.assertEqual((incident.offense, incident.location), (self.offense, "Main gate"))
        self.assertEqual(incident.description, "Seen entering without an ID.")
        self.assertEqual(incident.evidence_paths, [])

    def test_submission_is_audited_with_the_reporter_and_the_submission_time(self):
        incident = self.submit()

        (entry,) = AuditTrail.objects.all()
        self.assertEqual(entry.performed_by, self.reporter)
        self.assertEqual((entry.action, entry.entity_name, entry.record_id), ("INCIDENT_SUBMITTED", "IncidentReport", incident.pk))
        self.assertEqual(entry.performed_at, NOW)

    def test_evidence_is_validated_stored_and_referenced_from_the_report(self):
        incident = self.submit([jpeg("a.jpg"), SimpleUploadedFile("r.pdf", PDF, content_type="application/pdf")])

        incident.refresh_from_db()
        paths = incident.evidence_paths
        self.assertEqual(len(paths), 2)
        self.assertEqual(json.loads(incident.evidence_path), paths)
        store = EvidenceStore(self.root)
        with store.open(paths[0]) as first, store.open(paths[1]) as second:
            self.assertEqual((first.read(), second.read()), (JPEG, PDF))

    def test_the_student_number_is_normalized_before_the_lookup(self):
        incident = self.submit(data={"student_number": "  hsu-2030-0001 "})
        self.assertEqual(incident.student.student_number, "HSU-2030-0001")

    def test_an_incident_time_of_exactly_now_is_accepted(self):
        self.assertEqual(self.submit(data={"incident_datetime": NOW}).status, "UNDER_REVIEW")


class RejectedSubmissionTests(SubmissionTestCase):
    def rejected(self, files=(), **kwargs):
        with self.assertRaises(SubmissionRejected) as caught:
            self.submit(files, **kwargs)
        return caught.exception.errors

    def test_an_unknown_or_not_enrolled_student_is_rejected_and_nothing_is_stored(self):
        self.sis.add("HSU-2030-0002", enrolled=False)
        for number in ("HSU-2030-9999", "HSU-2030-0002"):
            errors = self.rejected(data={"student_number": number})
            self.assertEqual(errors, {"student_number": ["No enrolled student found with that number."]})
        self.assert_nothing_persisted()
        self.assertEqual(Student.objects.count(), 0)

    def test_an_unavailable_sis_rejects_the_report_rather_than_guessing(self):
        errors = self.rejected(sis=FakeSIS(unavailable=True))
        self.assertIn("not available", errors["student_number"][0])
        self.assert_nothing_persisted()

    def test_bad_evidence_is_rejected_before_anything_else_happens(self):
        fake = SimpleUploadedFile("evil.jpg", b"<html>", content_type="image/jpeg")
        errors = self.rejected([jpeg(), fake])
        self.assertIn("content does not match", errors["evidence"][0])
        self.assert_nothing_persisted()
        self.assertEqual(Student.objects.count(), 0)

    def test_an_incident_in_the_future_is_rejected(self):
        errors = self.rejected(data={"incident_datetime": NOW + timedelta(minutes=1)})
        self.assertEqual(errors, {"incident_datetime": ["The incident time cannot be in the future."]})
        self.assert_nothing_persisted()

    def test_every_problem_is_reported_together(self):
        errors = self.rejected(
            [SimpleUploadedFile("x.exe", b"MZ", content_type="image/jpeg")],
            data={"student_number": "HSU-2030-9999", "incident_datetime": NOW + timedelta(days=1)},
        )
        self.assertEqual(set(errors), {"evidence", "student_number", "incident_datetime"})


class WhoMaySubmitTests(SubmissionTestCase):
    def test_only_an_active_reporter_may_submit(self):
        for role in (Role.STUDENT, Role.PREFECT, Role.CLEARANCE, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                submit_incident_report(make_user(role), self.data(), sis=self.sis, now=NOW)
        inactive = make_user(Role.REPORTER, status=AccountStatus.INACTIVE)
        with self.assertRaises(PermissionDenied):
            submit_incident_report(inactive, self.data(), sis=self.sis, now=NOW)
        self.assert_nothing_persisted()


class FlakyStore(EvidenceStore):

    def save(self, incident_id, items):
        first = super().save(incident_id, items[:1])
        raise OSError("disk full after " + first[0])


class AtomicityTests(SubmissionTestCase):
    def test_a_storage_failure_rolls_back_the_report_and_its_audit_entry(self):
        with self.assertRaises(OSError):
            self.submit([jpeg("a.jpg"), jpeg("b.jpg")], store=FlakyStore(self.root))
        self.assertEqual(IncidentReport.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), 0)
        self.assertEqual(Student.objects.count(), 0)

    def test_a_failure_after_the_files_were_written_removes_them_again(self):
        def audit_store_goes_away(sender, instance, **kwargs):
            raise RuntimeError("audit store went away")

        post_save.connect(audit_store_goes_away, sender=AuditTrail)
        self.addCleanup(post_save.disconnect, audit_store_goes_away, sender=AuditTrail)

        with self.assertRaises(RuntimeError):
            self.submit([jpeg("a.jpg"), SimpleUploadedFile("r.pdf", PDF, content_type="application/pdf")])

        self.assertEqual(list(self.root.rglob("*.*")), [])
        self.assertEqual(IncidentReport.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), 0)


class IncidentReportedSignalTests(SubmissionTestCase):
    def test_the_event_is_sent_only_after_the_transaction_commits(self):
        received = []
        handler = lambda sender, incident, **kw: received.append(incident.pk)
        incident_reported.connect(handler)
        self.addCleanup(incident_reported.disconnect, handler)

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            incident = self.submit()
        self.assertEqual(received, [])
        for callback in callbacks:
            callback()
        self.assertEqual(received, [incident.pk])

    def test_a_failing_receiver_never_undoes_the_report(self):
        def broken(sender, **kwargs):
            raise RuntimeError("notification service down")

        incident_reported.connect(broken)
        self.addCleanup(incident_reported.disconnect, broken)

        with self.captureOnCommitCallbacks(execute=True):
            incident = self.submit()

        self.assertTrue(IncidentReport.objects.filter(pk=incident.pk).exists())

    def test_nothing_is_sent_for_a_rejected_report(self):
        received = []
        handler = lambda sender, **kw: received.append(1)
        incident_reported.connect(handler)
        self.addCleanup(incident_reported.disconnect, handler)

        with self.captureOnCommitCallbacks(execute=True), self.assertRaises(SubmissionRejected):
            self.submit(data={"student_number": "HSU-2030-9999"})
        self.assertEqual(received, [])
