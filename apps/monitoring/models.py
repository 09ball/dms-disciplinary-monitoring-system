from django.conf import settings
from django.db import models
from django.db.models import Q


class VerificationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"


class ServiceLog(models.Model):

    log_id = models.AutoField(primary_key=True)
    sanction = models.ForeignKey("adjudication.Sanction", on_delete=models.PROTECT, related_name="service_logs")
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        db_column="verified_by",
        related_name="verified_service_logs",
    )
    service_date = models.DateField()
    hours_rendered = models.DecimalField(max_digits=5, decimal_places=2)
    remarks = models.CharField(max_length=255, blank=True, default="")
    verification_status = models.CharField(
        max_length=10, choices=VerificationStatus.choices, default=VerificationStatus.PENDING
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(hours_rendered__gt=0), name="monitoring_servicelog_hours_positive"),
            models.CheckConstraint(
                condition=Q(verification_status__in=VerificationStatus.values),
                name="monitoring_servicelog_status_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        verification_status=VerificationStatus.PENDING,
                        verified_by__isnull=True,
                        verified_at__isnull=True,
                    )
                    | (
                        ~Q(verification_status=VerificationStatus.PENDING)
                        & Q(verified_by__isnull=False, verified_at__isnull=False)
                    )
                ),
                name="monitoring_servicelog_verifier_follows_status",
            ),
        ]

    def __str__(self) -> str:
        return f"Service log {self.log_id}"
