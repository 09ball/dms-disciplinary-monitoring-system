from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from accounts.models import Role
from adjudication.models import Sanction, SanctionClass, SanctionStatus
from adjudication.policy import (
    class_rank,
    ladder_value,
    local_date,
    stay_days,
)
from adjudication.rulebook import get_rulebook
from audit.models import AuditAction
from audit.services import write_audit
from incidents.evidence import EvidenceRejected, ValidatedEvidence
from students.services import refresh_standing

from .evidence import get_appeal_document_store, validate_appeal_document
from .models import Appeal, AppealStatus


class AppealError(Exception):
    pass


class AppealDocumentError(AppealError):

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class AppealResult:
    appeal: Appeal
    sanction: Sanction


def _require_active_role(user, role: str, label: str) -> None:
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied(f"Only an active {label} may do this.")
    if getattr(user, "role", None) != role:
        raise PermissionDenied(f"Only an active {label} may do this.")


def _locked_appeal(appeal_id: int) -> Appeal:
    return Appeal.objects.select_for_update().select_related(
        "sanction__violation__incident__offense", "sanction__violation__incident__student"
    ).get(pk=appeal_id)


def eligible_for_appeal(sanction: Sanction) -> bool:
    if sanction.status == SanctionStatus.FINALIZED:
        return True
    return (
        sanction.status == SanctionStatus.COMPLETED
        and sanction.final_sanction == SanctionClass.COMMUNITY_SERVICE
    )


def _validated_document(document):
    if document is None or isinstance(document, ValidatedEvidence):
        return document
    try:
        return validate_appeal_document(document)
    except EvidenceRejected as error:
        raise AppealDocumentError(error.problems) from error


def file_appeal(
    student_user,
    sanction,
    *,
    reason: str,
    document=None,
    now: datetime | None = None,
) -> Appeal:
    _require_active_role(student_user, Role.STUDENT, "student account")
    now = now or timezone.now()
    text = (reason or "").strip()
    if not text:
        raise AppealError("An appeal needs a written reason.")

    written: list[str] = []
    store = get_appeal_document_store()
    try:
        with transaction.atomic():
            sanction = (
                Sanction.objects.select_for_update()
                .select_related("violation__incident__student")
                .get(pk=sanction.pk)
            )
            if getattr(student_user, "student_id", None) != sanction.violation.incident.student_id:
                raise PermissionDenied("A student may appeal only their own sanction.")
            if not eligible_for_appeal(sanction):
                raise AppealError("This sanction is not open to appeal.")
            if Appeal.objects.filter(sanction=sanction).exists():
                raise AppealError("This sanction has already been appealed; only one appeal is allowed.")
            from adjudication import policy

            if not policy.appeal_window_open(sanction, on=local_date(now)):
                raise AppealError("The 10-day appeal window has closed.")

            accepted = _validated_document(document)
            appeal = Appeal.objects.create(sanction=sanction, reason=text, filed_at=now)
            if accepted is not None:
                path = store.save(appeal.pk, accepted)
                written.append(path)
                appeal.document_path = path
                appeal.save(update_fields=["document_path"])
            write_audit(
                actor=student_user,
                action=AuditAction.APPEAL_FILED,
                entity_name="Appeal",
                record_id=appeal.pk,
                at=now,
            )
    except BaseException:
        store.delete(written)
        raise
    return appeal


def _apply_upheld(appeal: Appeal, sanction: Sanction, *, resolved_at: datetime) -> None:
    stay = stay_days(appeal.filed_at, resolved_at)
    if sanction.final_sanction == SanctionClass.WARNING:
        sanction.status = SanctionStatus.COMPLETED
    elif sanction.final_sanction == SanctionClass.DISMISSAL:
        sanction.status = SanctionStatus.EFFECTIVE
    elif sanction.final_sanction == SanctionClass.SUSPENSION:
        if sanction.effective_from is not None:
            from datetime import timedelta

            sanction.effective_from = sanction.effective_from + timedelta(days=stay)


def _parameter_value(rulebook, *, sanction_class: str, severity: str, recurrence: int) -> int | None:
    if sanction_class not in (SanctionClass.COMMUNITY_SERVICE, SanctionClass.SUSPENSION):
        return None
    parameters = rulebook.parameters_for(sanction_class, severity, recurrence)
    if len(parameters) != 1:
        raise AppealError(
            f"The rulebook has {len(parameters)} parameter rows for {sanction_class}/{severity}/recurrence {recurrence}."
        )
    return parameters[0].required_hours if sanction_class == SanctionClass.COMMUNITY_SERVICE else parameters[0].suspension_days


def _apply_modified(
    appeal: Appeal,
    sanction: Sanction,
    *,
    new_sanction_class: str | None,
    required_hours: int | None,
    suspension_days: int | None,
    service_activity: str | None,
    resolution: str,
    resolved_at: datetime,
) -> None:
    rulebook = get_rulebook()
    violation = sanction.violation
    incident = violation.incident
    if sanction.final_sanction == SanctionClass.WARNING:
        raise AppealError("A Warning/Reprimand cannot be modified to a lower sanction.")
    if not new_sanction_class:
        raise AppealError("A modified outcome needs the lower sanction class.")
    if new_sanction_class not in SanctionClass.values:
        raise AppealError("Choose one of the four approved sanction classes.")

    try:
        current_value = ladder_value(
            sanction.final_sanction,
            required_hours=sanction.required_hours,
            suspension_days=sanction.suspension_days,
        )
    except Exception as error:
        raise AppealError(f"The current sanction terms are incomplete: {error}") from error

    target_hours = None
    target_days = None
    target_effective_from = None
    activity = None
    if new_sanction_class == SanctionClass.COMMUNITY_SERVICE:
        default_hours = _parameter_value(
            rulebook,
            sanction_class=SanctionClass.COMMUNITY_SERVICE,
            severity=incident.offense.severity,
            recurrence=violation.recurrence_count,
        )
        target_hours = required_hours if required_hours is not None else default_hours
        activity = (service_activity or sanction.service_activity or "").strip()
        if not activity:
            raise AppealError("A Community Service outcome needs a service activity.")
    elif new_sanction_class == SanctionClass.SUSPENSION:
        default_days = _parameter_value(
            rulebook,
            sanction_class=SanctionClass.SUSPENSION,
            severity=incident.offense.severity,
            recurrence=violation.recurrence_count,
        )
        target_days = suspension_days if suspension_days is not None else default_days
        target_effective_from = local_date(resolved_at)

    try:
        target_value = ladder_value(
            new_sanction_class, required_hours=target_hours, suspension_days=target_days
        )
    except Exception as error:
        raise AppealError(str(error)) from error
    if target_value >= current_value:
        raise AppealError("A modified sanction must be strictly lower on the severity ladder.")

    if (
        incident.offense.severity == "GRAVE"
        and class_rank(new_sanction_class) < class_rank(SanctionClass.COMMUNITY_SERVICE)
    ):
        text = (resolution or "").strip()
        prefix = rulebook.appeal_exceptional_prefix
        if not text.startswith(prefix) or not text[len(prefix):].strip():
            raise AppealError(
                f"A Grave offense cannot be modified below Community Service without a '{prefix}' justification."
            )

    was_completed = sanction.status == SanctionStatus.COMPLETED
    sanction.final_sanction = new_sanction_class
    sanction.required_hours = target_hours
    sanction.service_activity = activity
    sanction.suspension_days = target_days
    sanction.effective_from = target_effective_from
    if new_sanction_class == SanctionClass.WARNING:
        sanction.required_hours = None
        sanction.service_activity = None
        sanction.suspension_days = None
        sanction.effective_from = None
        sanction.status = SanctionStatus.COMPLETED
    elif was_completed:
        sanction.status = SanctionStatus.COMPLETED
    else:
        sanction.status = SanctionStatus.FINALIZED
    sanction.save(
        update_fields=[
            "final_sanction",
            "required_hours",
            "service_activity",
            "suspension_days",
            "effective_from",
            "status",
        ]
    )


def resolve_appeal(
    prefect,
    appeal,
    *,
    outcome: str,
    resolution: str,
    new_sanction_class: str | None = None,
    required_hours: int | None = None,
    suspension_days: int | None = None,
    service_activity: str | None = None,
    now: datetime | None = None,
) -> AppealResult:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    now = now or timezone.now()
    text = (resolution or "").strip()
    if outcome not in AppealStatus.values or outcome == AppealStatus.PENDING:
        raise AppealError("Choose Upheld, Modified or Overturned.")
    if not text:
        raise AppealError("An appeal resolution needs a written explanation.")

    with transaction.atomic():
        appeal = _locked_appeal(appeal.pk)
        if appeal.status != AppealStatus.PENDING:
            raise AppealError("This appeal has already been resolved.")
        sanction = (
            Sanction.objects.select_for_update()
            .select_related("violation__incident__offense", "violation__incident__student")
            .get(pk=appeal.sanction_id)
        )

        if outcome == AppealStatus.UPHELD:
            _apply_upheld(appeal, sanction, resolved_at=now)
            action = AuditAction.APPEAL_UPHELD
        elif outcome == AppealStatus.MODIFIED:
            _apply_modified(
                appeal,
                sanction,
                new_sanction_class=new_sanction_class,
                required_hours=required_hours,
                suspension_days=suspension_days,
                service_activity=service_activity,
                resolution=text,
                resolved_at=now,
            )
            action = AuditAction.APPEAL_MODIFIED
        else:
            sanction.status = SanctionStatus.VACATED
            action = AuditAction.APPEAL_OVERTURNED

        if outcome != AppealStatus.MODIFIED:
            sanction.save()
        appeal.status = outcome
        appeal.reviewed_by = prefect
        appeal.resolution = text
        appeal.resolved_at = now
        appeal.save(update_fields=["status", "reviewed_by", "resolution", "resolved_at"])
        write_audit(
            actor=prefect,
            action=action,
            entity_name="Appeal",
            record_id=appeal.pk,
            at=now,
        )
        refresh_standing(sanction.violation.incident.student)
    return AppealResult(appeal, sanction)
