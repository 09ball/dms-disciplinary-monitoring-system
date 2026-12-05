from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from accounts.models import Role
from adjudication.models import SanctionClass, SanctionStatus
from appeals.models import Appeal, AppealStatus
from audit.models import AuditAction, AuditTrail
from monitoring.models import VerificationStatus
from monitoring.services import (
    MonitoringError,
    record_service_log,
    record_suspension_served,
    service_deadline,
    verified_hours,
    verify_service_log,
)
from students.services import refresh_standing
from testsupport.factories import (
    make_finalized_sanction,
    make_incident,
    make_offense,
    make_user,
    make_violation,
)

NOW = datetime(2030, 1, 1, 10, 0, tzinfo=dt_timezone.utc)
TODAY = timezone.localtime(NOW).date()


class ServiceTestCase(TestCase):
    def setUp(self):
        self.prefect = make_user(Role.PREFECT)
        self.student = make_user(Role.STUDENT).student
        self.offense = make_offense(category="CD", severity="MINOR")

    def community_service(self, **overrides):
        violation = make_violation(
            incident=make_incident(student=self.student, offense=self.offense),
            recurrence_count=0,
            year_level=2,
        )
        values = {
            "final_sanction": SanctionClass.COMMUNITY_SERVICE,
            "required_hours": 15,
            "service_activity": "Library",
            "decided_at": NOW,
        }
        values.update(overrides)
        return make_finalized_sanction(violation=violation, **values)

    def suspension(self, **overrides):
        violation = make_violation(
            incident=make_incident(student=self.student, offense=self.offense),
            recurrence_count=0,
            year_level=2,
        )
        values = {
            "final_sanction": SanctionClass.SUSPENSION,
            "suspension_days": 3,
            "effective_from": date(2030, 1, 12),
            "decided_at": NOW,
        }
        values.update(overrides)
        return make_finalized_sanction(violation=violation, **values)


class CommunityServiceTests(ServiceTestCase):
    def test_only_verified_hours_count(self):
        sanction = self.community_service()
        verified = record_service_log(
            self.prefect, sanction, service_date=TODAY, hours_rendered=5, now=NOW
        )
        rejected = record_service_log(
            self.prefect, sanction, service_date=TODAY, hours_rendered=4, now=NOW
        )
        verify_service_log(self.prefect, verified, approve=True, now=NOW)
        verify_service_log(self.prefect, rejected, approve=False, now=NOW)
        rejected.refresh_from_db()
        self.assertEqual(verified_hours(sanction), 5)
        self.assertEqual(rejected.verification_status, VerificationStatus.REJECTED)

    def test_enough_verified_hours_complete_the_sanction_and_clear_standing(self):
        sanction = self.community_service()
        refresh_standing(self.student)
        self.assertEqual(self.student.standing_status, "PENDING_SANCTION")
        log = record_service_log(
            self.prefect, sanction, service_date=TODAY, hours_rendered=15, now=NOW
        )
        verify_service_log(self.prefect, log, approve=True, now=NOW)
        sanction.refresh_from_db()
        self.student.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.COMPLETED)
        self.assertEqual(self.student.standing_status, "CLEARED")
        self.assertEqual(
            AuditTrail.objects.filter(action=AuditAction.SERVICE_VERIFIED).count(), 1
        )

    def test_service_cannot_be_logged_before_notice_or_while_an_appeal_is_pending(self):
        sanction = self.community_service()
        with self.assertRaises(MonitoringError):
            record_service_log(
                self.prefect, sanction, service_date=TODAY - timedelta(days=1), hours_rendered=1, now=NOW
            )
        Appeal.objects.create(sanction=sanction, reason="Please review.", filed_at=NOW)
        with self.assertRaises(MonitoringError):
            record_service_log(
                self.prefect, sanction, service_date=TODAY, hours_rendered=1, now=NOW
            )

    def test_service_cannot_be_logged_inside_a_resolved_stay(self):
        sanction = self.community_service()
        Appeal.objects.create(
            sanction=sanction,
            reason="Please review.",
            filed_at=NOW,
            status=AppealStatus.UPHELD,
            reviewed_by=self.prefect,
            resolution="Stands.",
            resolved_at=NOW + timedelta(days=2),
        )
        with self.assertRaises(MonitoringError):
            record_service_log(
                self.prefect, sanction, service_date=TODAY + timedelta(days=1), hours_rendered=1, now=NOW
            )

    def test_the_deadline_is_notice_plus_sixty_days_plus_the_stay(self):
        sanction = self.community_service()
        self.assertEqual(service_deadline(sanction), date(2030, 3, 2))
        Appeal.objects.create(
            sanction=sanction,
            reason="Please review.",
            filed_at=NOW,
            status=AppealStatus.UPHELD,
            reviewed_by=self.prefect,
            resolution="Stands.",
            resolved_at=NOW + timedelta(days=2),
        )
        self.assertEqual(service_deadline(sanction), date(2030, 3, 5))

    def test_a_modified_outcome_starts_a_fresh_sixty_day_deadline_at_resolution(self):
        sanction = self.community_service()
        Appeal.objects.create(
            sanction=sanction,
            reason="Please review.",
            filed_at=NOW,
            status=AppealStatus.MODIFIED,
            reviewed_by=self.prefect,
            resolution="Hours reduced.",
            resolved_at=NOW + timedelta(days=5),
        )
        self.assertEqual(service_deadline(sanction), date(2030, 3, 7))

    def test_only_a_prefect_may_record_or_verify(self):
        sanction = self.community_service()
        for role in (Role.REPORTER, Role.STUDENT, Role.CLEARANCE, Role.ADMIN):
            with self.subTest(role=role), self.assertRaises(PermissionDenied):
                record_service_log(make_user(role), sanction, service_date=TODAY, hours_rendered=1, now=NOW)


class SuspensionTests(ServiceTestCase):
    def test_suspension_cannot_be_recorded_before_the_rulebook_completion_date(self):
        sanction = self.suspension()
        with self.assertRaises(MonitoringError):
            record_suspension_served(self.prefect, sanction, served_on=date(2030, 1, 14), now=NOW)

    def test_suspension_completes_on_the_earliest_date_and_clears_standing(self):
        sanction = self.suspension()
        refresh_standing(self.student)
        record_suspension_served(self.prefect, sanction, served_on=date(2030, 1, 15), now=NOW)
        sanction.refresh_from_db()
        self.student.refresh_from_db()
        self.assertEqual(sanction.status, SanctionStatus.COMPLETED)
        self.assertEqual(self.student.standing_status, "CLEARED")
        self.assertEqual(
            AuditTrail.objects.filter(action=AuditAction.SUSPENSION_SERVED).count(), 1
        )

    def test_suspension_cannot_be_served_while_an_appeal_is_pending(self):
        sanction = self.suspension()
        Appeal.objects.create(sanction=sanction, reason="Please review.", filed_at=NOW)
        with self.assertRaises(MonitoringError):
            record_suspension_served(self.prefect, sanction, served_on=date(2030, 2, 1), now=NOW)
