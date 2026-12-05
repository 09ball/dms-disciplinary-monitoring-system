from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class AppealStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    UPHELD = "UPHELD", "Upheld"
    MODIFIED = "MODIFIED", "Modified"
    OVERTURNED = "OVERTURNED", "Overturned"


RESOLVED_STATUSES = [AppealStatus.UPHELD, AppealStatus.MODIFIED, AppealStatus.OVERTURNED]


class Appeal(models.Model):
    appeal_id = models.AutoField(primary_key=True)
    sanction = models.OneToOneField("adjudication.Sanction", on_delete=models.PROTECT, related_name="appeal")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        db_column="reviewed_by",
        related_name="reviewed_appeals",
    )
    reason = models.TextField()
    document_path = models.CharField(max_length=255, null=True, blank=True)
    filed_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=12, choices=AppealStatus.choices, default=AppealStatus.PENDING)
    resolution = models.TextField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=AppealStatus.values), name="appeals_appeal_status_valid"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=AppealStatus.PENDING,
                        reviewed_by__isnull=True,
                        resolution__isnull=True,
                        resolved_at__isnull=True,
                    )
                    | (
                        Q(status__in=RESOLVED_STATUSES)
                        & Q(reviewed_by__isnull=False, resolution__isnull=False, resolved_at__isnull=False)
                        & ~Q(resolution="")
                    )
                ),
                name="appeals_appeal_resolution_fields_follow_status",
            ),
        ]

    def __str__(self) -> str:
        return f"Appeal {self.appeal_id}"
