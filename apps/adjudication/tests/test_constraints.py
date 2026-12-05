from datetime import date

from django.test import TestCase
from django.utils import timezone

from adjudication.models import Sanction, SanctionClass, SanctionStatus, Violation
from testsupport.db import refused_by_database
from testsupport.factories import make_finalized_sanction, make_incident, make_sanction, make_user, make_violation


class ViolationConstraintTests(TestCase):
    def test_year_level_must_be_between_1_and_4(self):
        for bad in (0, 5):
            with refused_by_database(self, "adjudication_violation_year_level_1_to_4"):
                make_violation(year_level=bad)
        for good in (1, 4):
            make_violation(year_level=good)

    def test_an_incident_becomes_at_most_one_violation(self):
        incident = make_incident()
        make_violation(incident)
        with refused_by_database(self, "UNIQUE KEY constraint", "adjudication_violation"):
            Violation.objects.create(incident=incident, recurrence_count=0, year_level=1)

    def test_a_violation_has_at_most_one_sanction(self):
        violation = make_violation()
        make_sanction(violation)
        with refused_by_database(self, "UNIQUE KEY constraint", "adjudication_sanction"):
            make_sanction(violation)


class SanctionValueListTests(TestCase):
    def test_status_and_classes_must_come_from_the_approved_lists(self):
        with refused_by_database(self, "adjudication_sanction_status_valid"):
            make_finalized_sanction(status="PAUSED")
        with refused_by_database(self, "adjudication_sanction_recommended_class_valid"):
            make_sanction(recommended_sanction="EXPULSION")
        with refused_by_database(self, "adjudication_sanction_final_class_valid"):
            make_finalized_sanction(final_sanction="EXPULSION")


class SanctionDecisionFieldTests(TestCase):
    def test_a_recommendation_carries_no_decision(self):
        make_sanction()
        with refused_by_database(self, "adjudication_sanction_decision_fields_follow_status"):
            make_sanction(final_sanction=SanctionClass.WARNING)
        with refused_by_database(self, "adjudication_sanction_decision_fields_follow_status"):
            make_sanction(decided_at=timezone.now())

    def test_a_decided_sanction_names_its_class_decider_and_time(self):
        prefect = make_user("PREFECT")
        base = {"status": SanctionStatus.FINALIZED}
        rule = "adjudication_sanction_decision_fields_follow_status"
        with refused_by_database(self, rule):
            make_sanction(**base, decided_by=prefect, decided_at=timezone.now())
        with refused_by_database(self, rule):
            make_sanction(**base, final_sanction=SanctionClass.WARNING, decided_at=timezone.now())
        with refused_by_database(self, rule):
            make_sanction(**base, final_sanction=SanctionClass.WARNING, decided_by=prefect)


class SanctionParameterTests(TestCase):
    def test_valid_finalized_shapes_for_each_class(self):
        make_finalized_sanction(final_sanction=SanctionClass.WARNING)
        make_finalized_sanction(final_sanction=SanctionClass.COMMUNITY_SERVICE)
        make_finalized_sanction(final_sanction=SanctionClass.SUSPENSION)
        make_finalized_sanction(final_sanction=SanctionClass.DISMISSAL)

    def test_community_service_needs_hours_and_an_activity(self):
        rule = "adjudication_sanction_service_terms_only_for_community_service"
        with refused_by_database(self, rule):
            make_finalized_sanction(final_sanction=SanctionClass.COMMUNITY_SERVICE, required_hours=None)
        with refused_by_database(self, rule):
            make_finalized_sanction(final_sanction=SanctionClass.COMMUNITY_SERVICE, service_activity=None)

    def test_only_community_service_carries_hours_and_an_activity(self):
        for other in (SanctionClass.WARNING, SanctionClass.SUSPENSION, SanctionClass.DISMISSAL):
            with refused_by_database(self, "adjudication_sanction_service_terms_only_for_community_service"):
                make_finalized_sanction(final_sanction=other, required_hours=15, service_activity="Cleaning")

    def test_suspension_needs_days_and_a_start_date(self):
        rule = "adjudication_sanction_suspension_terms_only_for_suspension"
        with refused_by_database(self, rule):
            make_finalized_sanction(final_sanction=SanctionClass.SUSPENSION, suspension_days=None)
        with refused_by_database(self, rule):
            make_finalized_sanction(final_sanction=SanctionClass.SUSPENSION, effective_from=None)

    def test_only_suspension_carries_days_and_a_start_date(self):
        for other in (SanctionClass.WARNING, SanctionClass.COMMUNITY_SERVICE, SanctionClass.DISMISSAL):
            with refused_by_database(self, "adjudication_sanction_suspension_terms_only_for_suspension"):
                make_finalized_sanction(final_sanction=other, suspension_days=3, effective_from=date(2030, 1, 1))

    def test_hours_and_days_must_be_approved_values(self):
        for hours in (15, 30, 45):
            make_finalized_sanction(final_sanction=SanctionClass.COMMUNITY_SERVICE, required_hours=hours)
        for days in (3, 5, 10):
            make_finalized_sanction(final_sanction=SanctionClass.SUSPENSION, suspension_days=days)
        with refused_by_database(self, "adjudication_sanction_required_hours_allowed"):
            make_finalized_sanction(final_sanction=SanctionClass.COMMUNITY_SERVICE, required_hours=20)
        with refused_by_database(self, "adjudication_sanction_suspension_days_allowed"):
            make_finalized_sanction(final_sanction=SanctionClass.SUSPENSION, suspension_days=4)


class SanctionStatusRuleTests(TestCase):
    def test_effective_is_for_dismissal_only(self):
        make_finalized_sanction(final_sanction=SanctionClass.DISMISSAL, status=SanctionStatus.EFFECTIVE)
        with refused_by_database(self, "adjudication_sanction_effective_only_for_dismissal"):
            make_finalized_sanction(final_sanction=SanctionClass.WARNING, status=SanctionStatus.EFFECTIVE)

    def test_a_dismissal_is_never_completed(self):
        with refused_by_database(self, "adjudication_sanction_dismissal_never_completed"):
            make_finalized_sanction(final_sanction=SanctionClass.DISMISSAL, status=SanctionStatus.COMPLETED)

    def test_other_classes_can_complete_or_be_vacated(self):
        make_finalized_sanction(final_sanction=SanctionClass.WARNING, status=SanctionStatus.COMPLETED)
        make_finalized_sanction(final_sanction=SanctionClass.DISMISSAL, status=SanctionStatus.VACATED)
        self.assertEqual(Sanction.objects.count(), 2)
