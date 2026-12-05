from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class AuditImmutableError(Exception):
    pass


class AuditAction(models.TextChoices):

    INCIDENT_SUBMITTED = "INCIDENT_SUBMITTED"
    INCIDENT_SUBSTANTIATED = "INCIDENT_SUBSTANTIATED"
    INCIDENT_NOT_SUBSTANTIATED = "INCIDENT_NOT_SUBSTANTIATED"
    RECOMMENDATION_GENERATED = "RECOMMENDATION_GENERATED"
    DECISION_APPROVED = "DECISION_APPROVED"
    DECISION_OVERRIDDEN = "DECISION_OVERRIDDEN"
    APPEAL_FILED = "APPEAL_FILED"
    APPEAL_UPHELD = "APPEAL_UPHELD"
    APPEAL_MODIFIED = "APPEAL_MODIFIED"
    APPEAL_OVERTURNED = "APPEAL_OVERTURNED"
    SERVICE_LOGGED = "SERVICE_LOGGED"
    SERVICE_VERIFIED = "SERVICE_VERIFIED"
    SERVICE_REJECTED = "SERVICE_REJECTED"
    SUSPENSION_SERVED = "SUSPENSION_SERVED"
    CLEARANCE_QUERIED = "CLEARANCE_QUERIED"
    CASE_RECORD_VIEWED = "CASE_RECORD_VIEWED"
    ACCESS_DENIED = "ACCESS_DENIED"
    SYSTEM_WARNING_COMPLETED = "SYSTEM_WARNING_COMPLETED"
    SYSTEM_DISMISSAL_EFFECTIVE = "SYSTEM_DISMISSAL_EFFECTIVE"


SYSTEM_ACTIONS = (AuditAction.SYSTEM_WARNING_COMPLETED, AuditAction.SYSTEM_DISMISSAL_EFFECTIVE)
SYSTEM_ENTITY = "Sanction"


class AppendOnlyQuerySet(models.QuerySet):

    def update(self, **kwargs):
        raise AuditImmutableError("Audit entries cannot be updated.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise AuditImmutableError("Audit entries cannot be updated.")

    def delete(self):
        raise AuditImmutableError("Audit entries cannot be deleted.")


class AuditTrail(models.Model):
    audit_id = models.BigAutoField(primary_key=True)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        db_column="performed_by",
        related_name="audit_entries",
    )
    action = models.CharField(max_length=40, choices=AuditAction.choices)
    entity_name = models.CharField(max_length=60)
    record_id = models.BigIntegerField()
    performed_at = models.DateTimeField(default=timezone.now)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        indexes = [models.Index(fields=["entity_name", "record_id"], name="audit_audittrail_entity_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(action__in=AuditAction.values), name="audit_audittrail_action_valid"
            ),
            models.CheckConstraint(
                condition=(
                    Q(performed_by__isnull=True, action__in=SYSTEM_ACTIONS, entity_name=SYSTEM_ENTITY)
                    | (Q(performed_by__isnull=False) & ~Q(action__in=SYSTEM_ACTIONS))
                ),
                name="audit_audittrail_actor_iff_person_action",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AuditImmutableError("Audit entries cannot be updated.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditImmutableError("Audit entries cannot be deleted.")

    def __str__(self) -> str:
        return f"{self.action} {self.entity_name}#{self.record_id}"
