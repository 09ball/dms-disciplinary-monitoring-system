from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import Role
from adjudication import policy
from adjudication.models import Sanction, SanctionClass, SanctionStatus
from appeals.models import Appeal, AppealStatus
from audit.models import AuditAction
from audit.services import write_audit
from students.services import refresh_standing

from .models import ServiceLog, VerificationStatus


class MonitoringError(Exception):
    pass


def _require_active_role(user, role: str, label: str) -> None:
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied(f"Only an active {label} may do this.")
    if getattr(user, "role", None) != role:
        raise PermissionDenied(f"Only an active {label} may do this.")


def verified_hours(sanction: Sanction) -> Decimal:
    total = sanction.service_logs.filter(verification_status=VerificationStatus.VERIFIED).aggregate(
        total=Sum("hours_rendered")
    )["total"]
    return total or Decimal("0")


def service_deadline(sanction: Sanction, *, as_of: datetime | None = None) -> date | None:
    return policy.community_service_deadline(sanction, as_of=as_of)


def _pending_appeal(sanction: Sanction) -> Appeal | None:
    return Appeal.objects.filter(sanction=sanction, status=AppealStatus.PENDING).first()


def _check_service_date(sanction: Sanction, service_date: date) -> None:
    notice = policy.notice_date(sanction)
    if notice is None:
        raise MonitoringError("The sanction has no notice date.")
    if service_date < notice:
        raise MonitoringError("Service cannot be recorded before the notice date.")
    appeal = Appeal.objects.filter(sanction=sanction).first()
    if appeal is not None:
        if appeal.status == AppealStatus.PENDING:
            raise MonitoringError("No new service may be recorded while an appeal is pending (automatic stay).")
        start = policy.local_date(appeal.filed_at)
        end = policy.local_date(appeal.resolved_at)
        if start and end and start <= service_date <= end:
            raise MonitoringError("Service cannot be recorded inside the appeal stay.")
        if appeal.status == AppealStatus.MODIFIED and end and service_date < end:
            raise MonitoringError("After a modified appeal, new service starts on the resolution date.")


def record_service_log(
    prefect,
    sanction,
    *,
    service_date: date,
    hours_rendered,
    remarks: str = "",
    now: datetime | None = None,
) -> ServiceLog:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    now = now or timezone.now()
    try:
        hours = Decimal(str(hours_rendered))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise MonitoringError("Hours rendered must be a number.") from error
    if not hours.is_finite() or hours <= 0:
        raise MonitoringError("Hours rendered must be a positive finite number.")

    with transaction.atomic():
        sanction = Sanction.objects.select_for_update().select_related(
            "violation__incident__student"
        ).get(pk=sanction.pk)
        if sanction.final_sanction != SanctionClass.COMMUNITY_SERVICE:
            raise MonitoringError("Service hours belong only to a Community Service sanction.")
        if sanction.status != SanctionStatus.FINALIZED:
            raise MonitoringError("Only a sanction still in progress can receive service hours.")
        _check_service_date(sanction, service_date)
        log = ServiceLog.objects.create(
            sanction=sanction,
            service_date=service_date,
            hours_rendered=hours,
            remarks=(remarks or "").strip(),
        )
        write_audit(
            actor=prefect,
            action=AuditAction.SERVICE_LOGGED,
            entity_name="ServiceLog",
            record_id=log.pk,
            at=now,
        )
    return log


def verify_service_log(
    prefect,
    log,
    *,
    approve: bool,
    now: datetime | None = None,
) -> ServiceLog:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    now = now or timezone.now()
    with transaction.atomic():
        log = ServiceLog.objects.select_for_update().select_related(
            "sanction__violation__incident__student"
        ).get(pk=log.pk)
        if log.verification_status != VerificationStatus.PENDING:
            raise MonitoringError("This service entry has already been verified or rejected.")
        sanction = log.sanction
        if sanction.final_sanction != SanctionClass.COMMUNITY_SERVICE:
            raise MonitoringError("Service hours belong only to a Community Service sanction.")

        log.verification_status = (
            VerificationStatus.VERIFIED if approve else VerificationStatus.REJECTED
        )
        log.verified_by = prefect
        log.verified_at = now
        log.save(update_fields=["verification_status", "verified_by", "verified_at"])

        action = AuditAction.SERVICE_VERIFIED if approve else AuditAction.SERVICE_REJECTED
        write_audit(
            actor=prefect,
            action=action,
            entity_name="ServiceLog",
            record_id=log.pk,
            at=now,
        )

        if (
            approve
            and sanction.status == SanctionStatus.FINALIZED
            and sanction.required_hours is not None
            and verified_hours(sanction) >= sanction.required_hours
        ):
            sanction.status = SanctionStatus.COMPLETED
            sanction.save(update_fields=["status"])
        refresh_standing(sanction.violation.incident.student)
    return log


def record_suspension_served(
    prefect,
    sanction,
    *,
    served_on: date,
    now: datetime | None = None,
) -> Sanction:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    now = now or timezone.now()
    with transaction.atomic():
        sanction = Sanction.objects.select_for_update().select_related(
            "violation__incident__student"
        ).get(pk=sanction.pk)
        if sanction.final_sanction != SanctionClass.SUSPENSION:
            raise MonitoringError("Suspension completion applies only to a Suspension sanction.")
        if sanction.status != SanctionStatus.FINALIZED:
            raise MonitoringError("Only a suspension still in progress can be recorded as served.")
        if _pending_appeal(sanction) is not None:
            raise MonitoringError("Suspension cannot be served while an appeal is pending (automatic stay).")
        if sanction.effective_from is None or sanction.suspension_days is None:
            raise MonitoringError("The suspension terms are incomplete.")
        earliest = sanction.effective_from + timedelta(days=sanction.suspension_days)
        if served_on < earliest:
            raise MonitoringError(f"The suspension cannot be recorded as served before {earliest.isoformat()}.")

        sanction.status = SanctionStatus.COMPLETED
        sanction.save(update_fields=["status"])
        write_audit(
            actor=prefect,
            action=AuditAction.SUSPENSION_SERVED,
            entity_name="Sanction",
            record_id=sanction.pk,
            at=now,
        )
        refresh_standing(sanction.violation.incident.student)
    return sanction
