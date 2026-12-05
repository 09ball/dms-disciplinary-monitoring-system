from django.test import TestCase
from django.utils import timezone

from appeals.models import Appeal, AppealStatus
from testsupport.db import refused_by_database
from testsupport.factories import make_appeal, make_finalized_sanction, make_user


class OneAppealPerSanctionTests(TestCase):

    def test_a_sanction_can_be_appealed_once(self):
        sanction = make_finalized_sanction()
        make_appeal(sanction)
        with refused_by_database(self, "UNIQUE KEY constraint", "appeals_appeal"):
            Appeal.objects.create(sanction=sanction, reason="Trying again.")
        self.assertEqual(Appeal.objects.filter(sanction=sanction).count(), 1)

    def test_different_sanctions_each_have_their_own_appeal(self):
        make_appeal(make_finalized_sanction())
        make_appeal(make_finalized_sanction())
        self.assertEqual(Appeal.objects.count(), 2)


class AppealResolutionFieldTests(TestCase):
    def test_a_pending_appeal_has_no_reviewer_resolution_or_time(self):
        make_appeal()
        reviewer = make_user("PREFECT")
        rule = "appeals_appeal_resolution_fields_follow_status"
        with refused_by_database(self, rule):
            make_appeal(reviewed_by=reviewer)
        with refused_by_database(self, rule):
            make_appeal(resolution="Done.")
        with refused_by_database(self, rule):
            make_appeal(resolved_at=timezone.now())

    def test_a_resolved_appeal_needs_reviewer_written_resolution_and_time(self):
        reviewer = make_user("PREFECT")
        resolved = {"status": AppealStatus.UPHELD, "reviewed_by": reviewer, "resolution": "Stands.", "resolved_at": timezone.now()}
        make_appeal(**resolved)
        rule = "appeals_appeal_resolution_fields_follow_status"
        for missing in ("reviewed_by", "resolution", "resolved_at"):
            with refused_by_database(self, rule):
                make_appeal(**{**resolved, missing: None})
        with refused_by_database(self, rule):
            make_appeal(**{**resolved, "resolution": ""})

    def test_every_resolved_outcome_is_accepted_and_unknown_statuses_are_not(self):
        reviewer = make_user("PREFECT")
        for status in (AppealStatus.UPHELD, AppealStatus.MODIFIED, AppealStatus.OVERTURNED):
            make_appeal(status=status, reviewed_by=reviewer, resolution="Decided.", resolved_at=timezone.now())
        both = ("appeals_appeal_status_valid", "appeals_appeal_resolution_fields_follow_status")
        with refused_by_database(self, "CHECK constraint", any_of=both):
            make_appeal(status="WITHDRAWN")
