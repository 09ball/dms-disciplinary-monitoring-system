from django.test import TestCase
from django.utils import timezone

from monitoring.models import VerificationStatus
from testsupport.db import refused_by_database
from testsupport.factories import make_finalized_sanction, make_service_log, make_user


class ServiceLogConstraintTests(TestCase):
    def test_hours_must_be_positive(self):
        make_service_log(hours_rendered="0.50")
        for bad in (0, -1):
            with refused_by_database(self, "monitoring_servicelog_hours_positive"):
                make_service_log(hours_rendered=bad)

    def test_a_sanction_can_have_many_log_entries(self):
        sanction = make_finalized_sanction(final_sanction="COMMUNITY_SERVICE")
        make_service_log(sanction)
        make_service_log(sanction)
        self.assertEqual(sanction.service_logs.count(), 2)

    def test_a_pending_entry_has_no_verifier_or_time(self):
        verifier = make_user("PREFECT")
        rule = "monitoring_servicelog_verifier_follows_status"
        with refused_by_database(self, rule):
            make_service_log(verified_by=verifier)
        with refused_by_database(self, rule):
            make_service_log(verified_at=timezone.now())

    def test_a_verified_or_rejected_entry_names_who_and_when(self):
        verifier = make_user("PREFECT")
        for status in (VerificationStatus.VERIFIED, VerificationStatus.REJECTED):
            make_service_log(verification_status=status, verified_by=verifier, verified_at=timezone.now())
            rule = "monitoring_servicelog_verifier_follows_status"
            with refused_by_database(self, rule):
                make_service_log(verification_status=status, verified_at=timezone.now())
            with refused_by_database(self, rule):
                make_service_log(verification_status=status, verified_by=verifier)

    def test_status_must_be_approved(self):
        verifier = make_user("PREFECT")
        with refused_by_database(self, "monitoring_servicelog_status_valid"):
            make_service_log(verification_status="MAYBE", verified_by=verifier, verified_at=timezone.now())
