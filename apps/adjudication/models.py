from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from students.models import YEAR_LEVELS


class SanctionClass(models.TextChoices):

    WARNING = "WARNING", "Warning/Reprimand"
    COMMUNITY_SERVICE = "COMMUNITY_SERVICE", "Community Service"
    SUSPENSION = "SUSPENSION", "Suspension"
    DISMISSAL = "DISMISSAL", "Dismissal"


class SanctionStatus(models.TextChoices):
    RECOMMENDED = "RECOMMENDED", "Recommended"
    FINALIZED = "FINALIZED", "Finalized"
    COMPLETED = "COMPLETED", "Completed"
    VACATED = "VACATED", "Vacated"
    EFFECTIVE = "EFFECTIVE", "Effective"


COMMUNITY_SERVICE_HOURS = (15, 30, 45)
SUSPENSION_DAYS = (3, 5, 10)


class Violation(models.Model):

    violation_id = models.AutoField(primary_key=True)
    incident = models.OneToOneField(
        "incidents.IncidentReport", on_delete=models.PROTECT, related_name="violation"
    )
    recurrence_count = models.PositiveSmallIntegerField()
    year_level = models.PositiveSmallIntegerField()
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(year_level__gte=min(YEAR_LEVELS), year_level__lte=max(YEAR_LEVELS)),
                name="adjudication_violation_year_level_1_to_4",
            ),
        ]

    def __str__(self) -> str:
        return f"Violation {self.violation_id}"


class Sanction(models.Model):
    sanction_id = models.AutoField(primary_key=True)
    violation = models.OneToOneField(Violation, on_delete=models.PROTECT, related_name="sanction")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        db_column="decided_by",
        related_name="decided_sanctions",
    )
    recommended_sanction = models.CharField(max_length=20, choices=SanctionClass.choices)
    model_version = models.CharField(max_length=50)
    rule_trace = models.TextField(help_text="JSON text; see the rule-trace format of the rulebook.")
    final_sanction = models.CharField(max_length=20, choices=SanctionClass.choices, null=True, blank=True)
    override_reason = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=SanctionStatus.choices, default=SanctionStatus.RECOMMENDED)
    decided_at = models.DateTimeField(null=True, blank=True)
    required_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    service_activity = models.CharField(max_length=200, null=True, blank=True)
    suspension_days = models.PositiveSmallIntegerField(null=True, blank=True)
    effective_from = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=SanctionStatus.values), name="adjudication_sanction_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(recommended_sanction__in=SanctionClass.values),
                name="adjudication_sanction_recommended_class_valid",
            ),
            models.CheckConstraint(
                condition=Q(final_sanction__isnull=True) | Q(final_sanction__in=SanctionClass.values),
                name="adjudication_sanction_final_class_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=SanctionStatus.RECOMMENDED,
                        final_sanction__isnull=True,
                        decided_by__isnull=True,
                        decided_at__isnull=True,
                    )
                    | (
                        ~Q(status=SanctionStatus.RECOMMENDED)
                        & Q(final_sanction__isnull=False, decided_by__isnull=False, decided_at__isnull=False)
                    )
                ),
                name="adjudication_sanction_decision_fields_follow_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        final_sanction=SanctionClass.COMMUNITY_SERVICE,
                        required_hours__isnull=False,
                        service_activity__isnull=False,
                    )
                    | (
                        ~Q(final_sanction=SanctionClass.COMMUNITY_SERVICE)
                        & Q(required_hours__isnull=True, service_activity__isnull=True)
                    )
                ),
                name="adjudication_sanction_service_terms_only_for_community_service",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        final_sanction=SanctionClass.SUSPENSION,
                        suspension_days__isnull=False,
                        effective_from__isnull=False,
                    )
                    | (
                        ~Q(final_sanction=SanctionClass.SUSPENSION)
                        & Q(suspension_days__isnull=True, effective_from__isnull=True)
                    )
                ),
                name="adjudication_sanction_suspension_terms_only_for_suspension",
            ),
            models.CheckConstraint(
                condition=Q(required_hours__isnull=True) | Q(required_hours__in=COMMUNITY_SERVICE_HOURS),
                name="adjudication_sanction_required_hours_allowed",
            ),
            models.CheckConstraint(
                condition=Q(suspension_days__isnull=True) | Q(suspension_days__in=SUSPENSION_DAYS),
                name="adjudication_sanction_suspension_days_allowed",
            ),
            models.CheckConstraint(
                condition=~Q(status=SanctionStatus.EFFECTIVE) | Q(final_sanction=SanctionClass.DISMISSAL),
                name="adjudication_sanction_effective_only_for_dismissal",
            ),
            models.CheckConstraint(
                condition=~Q(status=SanctionStatus.COMPLETED) | ~Q(final_sanction=SanctionClass.DISMISSAL),
                name="adjudication_sanction_dismissal_never_completed",
            ),
        ]

    def __str__(self) -> str:
        return f"Sanction {self.sanction_id}"
