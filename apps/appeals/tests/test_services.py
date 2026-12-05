import tempfile
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.signals import post_save
from django.test import TestCase, override_settings

from accounts.models import Role
from adjudication.models import SanctionClass, SanctionStatus
from appeals.models import Appeal, AppealStatus
from appeals.services import AppealDocumentError, AppealError, file_appeal, resolve_appeal
from audit.models import AuditAction, AuditTrail
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_student,
    make_user,
    make_violation,
)

NOW = datetime(2030, 1, 1, 10, 0, tzinfo=dt_timezone.utc)
PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"


class AppealTestCase(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.evidence_root = Path(tmp.name) / "evidence"
        override = override_settings(EVIDENCE_ROOT=self.evidence_root)
        override.enable()
        self.addCleanup(override.disable)

        self.prefect = make_user(Role.PREFECT)
        self.decider = make_user(Role.PREFECT)
        self.student = make_student()
        self.student_user = make_user(Role.STUDENT, student=self.student)

    def document(self, name="proof.pdf", content=PDF, content_type="application/pdf"):
        return SimpleUploadedFile(name, content, content_type=content_type)

    def stored_files(self):
        return [p for p in self.evidence_root.rglob("*") if p.is_file()]

    def finalized(
        self,
        *,
        final_sanction=SanctionClass.WARNING,
        decided_at=NOW,
        **overrides,
    ):
        offense = make_offense(category="CD", severity="MINOR")
        incident = make_incident(student=self.student, offense=offense)
        violation = make_violation(incident=incident, recurrence_count=0, year_level=2)
        return make_finalized_sanction(
            violation=violation,
            final_sanction=final_sanction,
            decided_by=self.decider,
            decided_at=decided_at,
            **overrides,
        )


class FilingTests(AppealTestCase):
    def test_a_student_may_file_on_the_last_day_of_the_window(self):
        sanction = self.finalized()
        appeal = file_appeal(
            self.student_user, sanction, reason="Please review.", now=NOW + timedelta(days=10)
        )
        self.assertEqual(appeal.status, AppealStatus.PENDING)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.APPEAL_FILED)

    def test_filing_after_the_window_is_refused(self):
        sanction = self.finalized()
        with self.assertRaises(AppealError):
            file_appeal(self.student_user, sanction, reason="Late.", now=NOW + timedelta(days=11))
        self.assertEqual(Appeal.objects.count(), 0)

    def test_one_appeal_per_sanction(self):
        sanction = self.finalized()
        file_appeal(self.student_user, sanction, reason="First.", now=NOW)
        with self.assertRaises(AppealError):
            file_appeal(self.student_user, sanction, reason="Second.", now=NOW)
        self.assertEqual(Appeal.objects.count(), 1)

    def test_a_student_cannot_appeal_another_students_sanction(self):
        other_student = make_user(Role.STUDENT).student
        offense = make_offense(category="CD", severity="MINOR")
        incident = make_incident(student=other_student, offense=offense)
        violation = make_violation(incident=incident)
        sanction = make_finalized_sanction(violation=violation, decided_at=NOW)
        with self.assertRaises(PermissionDenied):
            file_appeal(self.student_user, sanction, reason="Not mine.", now=NOW)

    def test_only_a_student_account_may_file(self):
        sanction = self.finalized()
        for role in (Role.REPORTER, Role.PREFECT, Role.CLEARANCE, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                file_appeal(make_user(role), sanction, reason="No.", now=NOW)

    def test_a_reason_is_required(self):
        sanction = self.finalized()
        with self.assertRaises(AppealError):
            file_appeal(self.student_user, sanction, reason="  ", now=NOW)

    def test_a_completed_community_service_sanction_can_still_be_appealed(self):
        sanction = self.finalized(
            final_sanction=SanctionClass.COMMUNITY_SERVICE,
            status=SanctionStatus.COMPLETED,
            required_hours=15,
            service_activity="Library",
        )
        appeal = file_appeal(self.student_user, sanction, reason="Outcome review.", now=NOW)
        self.assertEqual(appeal.status, AppealStatus.PENDING)

    def test_a_completed_warning_is_not_appealable(self):
        sanction = self.finalized(status=SanctionStatus.COMPLETED)
        with self.assertRaises(AppealError):
            file_appeal(self.student_user, sanction, reason="Too late.", now=NOW)


class AppealDocumentFilingTests(AppealTestCase):
    def test_a_proof_document_is_stored_under_the_appeal_with_a_server_chosen_name(self):
        sanction = self.finalized()
        appeal = file_appeal(
            self.student_user,
            sanction,
            reason="Please review with this proof.",
            document=self.document(),
            now=NOW,
        )
        self.assertRegex(appeal.document_path, r"^appeals/\d+/[0-9a-f]{32}\.pdf$")
        self.assertNotIn("proof", appeal.document_path)
        self.assertEqual((self.evidence_root / appeal.document_path).read_bytes(), PDF)

    def test_an_invalid_proof_document_is_refused_and_nothing_is_created(self):
        sanction = self.finalized()
        with self.assertRaises(AppealDocumentError):
            file_appeal(
                self.student_user,
                sanction,
                reason="Please review.",
                document=SimpleUploadedFile(
                    "proof.jpg", b"<html>not a picture</html>", content_type="image/jpeg"
                ),
                now=NOW,
            )
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    @override_settings(EVIDENCE_MAX_FILE_BYTES=100)
    def test_an_oversized_proof_document_is_refused(self):
        sanction = self.finalized()
        with self.assertRaises(AppealDocumentError):
            file_appeal(
                self.student_user,
                sanction,
                reason="Please review.",
                document=self.document(content=b"%PDF-" + b"\x00" * 200),
                now=NOW,
            )
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_the_one_appeal_rule_still_holds_with_a_document(self):
        sanction = self.finalized()
        file_appeal(
            self.student_user,
            sanction,
            reason="First.",
            document=self.document(),
            now=NOW,
        )
        with self.assertRaises(AppealError):
            file_appeal(
                self.student_user,
                sanction,
                reason="Second.",
                document=self.document(),
                now=NOW,
            )
        self.assertEqual(Appeal.objects.count(), 1)
        self.assertEqual(len(self.stored_files()), 1)

    def test_the_deadline_still_holds_with_a_document(self):
        sanction = self.finalized()
        with self.assertRaises(AppealError):
            file_appeal(
                self.student_user,
                sanction,
                reason="Late.",
                document=self.document(),
                now=NOW + timedelta(days=11),
            )
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_another_students_sanction_cannot_receive_a_document(self):
        other_student = make_user(Role.STUDENT).student
        offense = make_offense(category="CD", severity="MINOR")
        incident = make_incident(student=other_student, offense=offense)
        violation = make_violation(incident=incident)
        sanction = make_finalized_sanction(violation=violation, decided_at=NOW)
        with self.assertRaises(PermissionDenied):
            file_appeal(
                self.student_user,
                sanction,
                reason="Not mine.",
                document=self.document(),
                now=NOW,
            )
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_a_failure_after_the_document_is_written_removes_the_file(self):
        sanction = self.finalized()

        def broken(sender, instance, **kwargs):
            raise RuntimeError("audit store down")

        post_save.connect(broken, sender=AuditTrail)
        self.addCleanup(post_save.disconnect, broken, sender=AuditTrail)
        with self.assertRaises(RuntimeError):
            file_appeal(
                self.student_user,
                sanction,
                reason="Please review.",
                document=self.document(),
                now=NOW,
            )
        self.assertEqual(Appeal.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])


class ResolutionTests(AppealTestCase):
    def appeal(self, sanction, *, filed_at=NOW):
        return file_appeal(self.student_user, sanction, reason="Please review.", now=filed_at)

    def test_upheld_warning_completes(self):
        sanction = self.finalized()
        appeal = self.appeal(sanction)
        resolve_appeal(
            self.prefect,
            appeal,
            outcome=AppealStatus.UPHELD,
            resolution="The decision stands.",
            now=NOW + timedelta(days=2),
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.COMPLETED)
        self.assertEqual(AuditTrail.objects.filter(action=AuditAction.APPEAL_UPHELD).count(), 1)

    def test_upheld_dismissal_becomes_effective(self):
        sanction = self.finalized(final_sanction=SanctionClass.DISMISSAL)
        appeal = self.appeal(sanction)
        resolve_appeal(
            self.prefect,
            appeal,
            outcome=AppealStatus.UPHELD,
            resolution="The decision stands.",
            now=NOW + timedelta(days=1),
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.EFFECTIVE)

    def test_upheld_suspension_start_is_shifted_by_the_inclusive_stay(self):
        sanction = self.finalized(
            final_sanction=SanctionClass.SUSPENSION,
            suspension_days=3,
            effective_from=date(2030, 1, 12),
        )
        appeal = self.appeal(sanction)
        resolve_appeal(
            self.prefect,
            appeal,
            outcome=AppealStatus.UPHELD,
            resolution="The decision stands.",
            now=NOW + timedelta(days=2),
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.effective_from, date(2030, 1, 15))

    def test_modified_may_lower_community_service_hours(self):
        sanction = self.finalized(
            final_sanction=SanctionClass.COMMUNITY_SERVICE,
            required_hours=30,
            service_activity="Library",
        )
        appeal = self.appeal(sanction)
        resolve_appeal(
            self.prefect,
            appeal,
            outcome=AppealStatus.MODIFIED,
            resolution="Hours reduced.",
            new_sanction_class=SanctionClass.COMMUNITY_SERVICE,
            required_hours=15,
            service_activity="Library",
            now=NOW + timedelta(days=2),
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, SanctionClass.COMMUNITY_SERVICE)
        self.assertEqual(sanction.required_hours, 15)
        self.assertEqual(sanction.status, SanctionStatus.FINALIZED)
        self.assertEqual(AuditTrail.objects.filter(action=AuditAction.APPEAL_MODIFIED).count(), 1)

    def test_modified_cannot_go_up_or_stay_equal(self):
        sanction = self.finalized(
            final_sanction=SanctionClass.SUSPENSION, suspension_days=5, effective_from=date(2030, 1, 12)
        )
        appeal = self.appeal(sanction)
        with self.assertRaises(AppealError):
            resolve_appeal(
                self.prefect,
                appeal,
                outcome=AppealStatus.MODIFIED,
                resolution="No change.",
                new_sanction_class=SanctionClass.SUSPENSION,
                suspension_days=5,
                now=NOW + timedelta(days=2),
            )

    def test_grave_below_community_service_needs_an_exceptional_resolution(self):
        sanction = self.finalized(
            final_sanction=SanctionClass.SUSPENSION, suspension_days=5, effective_from=date(2030, 1, 12)
        )
        sanction.violation.incident.offense.severity = "GRAVE"
        sanction.violation.incident.offense.save(update_fields=["severity"])
        appeal = self.appeal(sanction)
        with self.assertRaises(AppealError):
            resolve_appeal(
                self.prefect,
                appeal,
                outcome=AppealStatus.MODIFIED,
                resolution="Too lenient.",
                new_sanction_class=SanctionClass.WARNING,
                now=NOW + timedelta(days=2),
            )
        resolve_appeal(
            self.prefect,
            appeal,
            outcome=AppealStatus.MODIFIED,
            resolution="Exceptional: documented mitigation.",
            new_sanction_class=SanctionClass.WARNING,
            now=NOW + timedelta(days=2),
        )
        sanction.refresh_from_db()
        self.assertEqual(sanction.final_sanction, SanctionClass.WARNING)
        self.assertEqual(sanction.status, SanctionStatus.COMPLETED)

    def test_overturned_vacates_and_clears_standing(self):
        sanction = self.finalized(final_sanction=SanctionClass.SUSPENSION, suspension_days=3, effective_from=date(2030, 1, 12))
        from students.services import refresh_standing

        refresh_standing(self.student)
        self.assertEqual(self.student.standing_status, "PENDING_SANCTION")
        appeal = self.appeal(sanction)
        resolve_appeal(
            self.prefect,
            appeal,
            outcome=AppealStatus.OVERTURNED,
            resolution="Evidence did not support the finding.",
            now=NOW + timedelta(days=1),
        )
        sanction.refresh_from_db()
        self.student.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.VACATED)
        self.assertEqual(self.student.standing_status, "CLEARED")

    def test_only_an_active_prefect_may_resolve_and_resolution_needs_text(self):
        sanction = self.finalized()
        appeal = self.appeal(sanction)
        for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                resolve_appeal(make_user(role), appeal, outcome=AppealStatus.UPHELD, resolution="Stand.")
        with self.assertRaises(AppealError):
            resolve_appeal(self.prefect, appeal, outcome=AppealStatus.UPHELD, resolution="  ")
        self.assertEqual(appeal.status, AppealStatus.PENDING)
