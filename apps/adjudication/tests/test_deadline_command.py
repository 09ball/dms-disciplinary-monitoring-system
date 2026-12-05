from datetime import datetime, timedelta, timezone as dt_timezone
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from adjudication.models import SanctionClass, SanctionStatus
from appeals.models import Appeal, AppealStatus
from audit.models import AuditAction, AuditTrail
from testsupport.factories import make_finalized_sanction, make_incident, make_offense, make_user, make_violation

NOW = datetime(2030, 1, 1, 10, 0, tzinfo=dt_timezone.utc)


class DeadlineCommandTests(TestCase):
    def finalized(self, final_sanction=SanctionClass.WARNING, *, decided_at=NOW):
        student = make_user("STUDENT").student
        offense = make_offense(category="CD", severity="MINOR")
        violation = make_violation(incident=make_incident(student=student, offense=offense))
        return make_finalized_sanction(
            violation=violation,
            final_sanction=final_sanction,
            decided_at=decided_at,
            **(
                {"required_hours": 15, "service_activity": "Library"}
                if final_sanction == SanctionClass.COMMUNITY_SERVICE
                else {}
            ),
        )

    def run_command(self, *, when=NOW + timedelta(days=11), dry_run=False):
        output = StringIO()
        call_command(
            "advance_deadlines",
            now=when.isoformat(),
            dry_run=dry_run,
            stdout=output,
        )
        return output.getvalue()

    def test_warning_completes_after_the_window_with_a_system_audit_entry(self):
        warning = self.finalized()
        self.run_command()
        warning.refresh_from_db()
        self.assertEqual(warning.status, SanctionStatus.COMPLETED)
        entry = AuditTrail.objects.get()
        self.assertEqual(entry.action, AuditAction.SYSTEM_WARNING_COMPLETED)
        self.assertIsNone(entry.performed_by)
        self.assertEqual((entry.entity_name, entry.record_id), ("Sanction", warning.pk))

    def test_dismissal_becomes_effective_after_the_window(self):
        dismissal = self.finalized(SanctionClass.DISMISSAL)
        self.run_command()
        dismissal.refresh_from_db()
        self.assertEqual(dismissal.status, SanctionStatus.EFFECTIVE)
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.SYSTEM_DISMISSAL_EFFECTIVE)

    def test_a_repeat_run_is_idempotent(self):
        self.finalized()
        self.finalized(SanctionClass.DISMISSAL)
        self.run_command()
        before = AuditTrail.objects.count()
        self.run_command(when=NOW + timedelta(days=12))
        self.assertEqual(AuditTrail.objects.count(), before)

    def test_a_pending_timely_appeal_blocks_the_transition(self):
        warning = self.finalized()
        Appeal.objects.create(sanction=warning, reason="Please review.", filed_at=NOW)
        self.run_command()
        warning.refresh_from_db()
        self.assertEqual(warning.status, SanctionStatus.FINALIZED)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_a_late_appeal_record_does_not_stay_the_deadline(self):
        warning = self.finalized()
        Appeal.objects.create(
            sanction=warning, reason="Too late.", filed_at=NOW + timedelta(days=20)
        )
        self.run_command()
        warning.refresh_from_db()
        self.assertEqual(warning.status, SanctionStatus.COMPLETED)

    def test_a_settled_timely_appeal_is_not_returned_to_the_deadline_command(self):
        warning = self.finalized()
        Appeal.objects.create(
            sanction=warning,
            reason="Please review.",
            filed_at=NOW,
            status=AppealStatus.UPHELD,
            reviewed_by=make_user("PREFECT"),
            resolution="Stands.",
            resolved_at=NOW + timedelta(days=1),
        )
        warning.status = SanctionStatus.COMPLETED
        warning.save(update_fields=["status"])
        self.run_command()
        warning.refresh_from_db()
        self.assertEqual(warning.status, SanctionStatus.COMPLETED)

    def test_the_window_is_not_yet_closed_on_the_last_day(self):
        warning = self.finalized()
        self.run_command(when=NOW + timedelta(days=10))
        warning.refresh_from_db()
        self.assertEqual(warning.status, SanctionStatus.FINALIZED)

    def test_community_service_is_not_a_deadline_transition(self):
        service = self.finalized(SanctionClass.COMMUNITY_SERVICE)
        self.run_command()
        service.refresh_from_db()
        self.assertEqual(service.status, SanctionStatus.FINALIZED)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_dry_run_changes_nothing(self):
        warning = self.finalized()
        self.run_command(dry_run=True)
        warning.refresh_from_db()
        self.assertEqual(warning.status, SanctionStatus.FINALIZED)
        self.assertEqual(AuditTrail.objects.count(), 0)
