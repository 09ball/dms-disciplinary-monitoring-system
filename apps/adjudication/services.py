import json
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditAction
from audit.services import write_audit
from incidents.models import IncidentReport, IncidentStatus
from students.services import refresh_standing

from . import policy
from .advisory import AdvisoryError, AdvisoryInput, Recommendation, recommend
from .models import Sanction, SanctionClass, SanctionStatus, Violation
from .trace import read_trace


class WorkflowError(Exception):
    pass


@dataclass(frozen=True)
class SubstantiationResult:
    incident: IncidentReport
    violation: Violation
    sanction: Sanction
    recommendation: Recommendation


@dataclass(frozen=True)
class EvaluationResult:
    incident: IncidentReport
    violation: Violation
    sanction: Sanction
    created: bool


def _require_active_role(user, role: str, label: str) -> None:
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied(f"Only an active {label} may do this.")
    if getattr(user, "role", None) != role:
        raise PermissionDenied(f"Only an active {label} may do this.")


def _locked_incident(incident_id: int) -> IncidentReport:
    return (
        IncidentReport.objects.select_for_update()
        .select_related("student", "offense", "reported_by")
        .get(pk=incident_id)
    )


def prior_recurrence(student, category: str) -> int:
    return (
        Violation.objects.filter(
            incident__student=student,
            incident__offense__category=category,
        )
        .filter(Q(sanction__isnull=True) | ~Q(sanction__status=SanctionStatus.VACATED))
        .count()
    )


def substantiate_incident(
    prefect,
    incident,
    *,
    now: datetime | None = None,
    model_path=None,
    rulebook=None,
) -> SubstantiationResult:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    now = now or timezone.now()
    with transaction.atomic():
        incident = _locked_incident(incident.pk)
        if incident.status != IncidentStatus.UNDER_REVIEW:
            raise WorkflowError("Only an incident under review can be substantiated.")
        student = incident.student
        recurrence = prior_recurrence(student, incident.offense.category)
        try:
            recommendation = recommend(
                AdvisoryInput(
                    category=incident.offense.category,
                    severity=incident.offense.severity,
                    recurrence=recurrence,
                    year_level=student.year_level,
                ),
                model_path=model_path,
                rulebook=rulebook,
            )
        except AdvisoryError as error:
            raise WorkflowError(str(error)) from error

        if recommendation.recommended_sanction is None:
            raise WorkflowError("The rulebook has no baseline sanction for this profile.")

        violation = Violation.objects.create(
            incident=incident,
            recurrence_count=recurrence,
            year_level=student.year_level,
            recorded_at=now,
        )
        incident.status = IncidentStatus.SUBSTANTIATED
        incident.save(update_fields=["status"])
        sanction = Sanction.objects.create(
            violation=violation,
            recommended_sanction=recommendation.recommended_sanction,
            model_version=recommendation.model_version,
            rule_trace=json.dumps(recommendation.to_trace(), sort_keys=True),
            status=SanctionStatus.RECOMMENDED,
        )
        write_audit(
            actor=prefect,
            action=AuditAction.INCIDENT_SUBSTANTIATED,
            entity_name="IncidentReport",
            record_id=incident.pk,
            at=now,
        )
        write_audit(
            actor=prefect,
            action=AuditAction.RECOMMENDATION_GENERATED,
            entity_name="Sanction",
            record_id=sanction.pk,
            at=now,
        )
    return SubstantiationResult(incident, violation, sanction, recommendation)


def evaluate_incident(prefect, incident) -> EvaluationResult:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    with transaction.atomic():
        incident = _locked_incident(incident.pk)
        if incident.status != IncidentStatus.SUBSTANTIATED:
            raise WorkflowError("Only a substantiated incident has an advisory to return.")
        violation = Violation.objects.select_related("sanction").filter(incident=incident).first()
        if violation is None:
            raise WorkflowError("The incident has no violation record to evaluate.")
        try:
            sanction = violation.sanction
        except Sanction.DoesNotExist as error:
            raise WorkflowError("The incident has no advisory to return.") from error
        return EvaluationResult(incident, violation, sanction, created=False)


def not_substantiate_incident(prefect, incident, *, now: datetime | None = None) -> IncidentReport:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    now = now or timezone.now()
    with transaction.atomic():
        incident = _locked_incident(incident.pk)
        if incident.status != IncidentStatus.UNDER_REVIEW:
            raise WorkflowError("Only an incident under review can be found not substantiated.")
        incident.status = IncidentStatus.NOT_SUBSTANTIATED
        incident.save(update_fields=["status"])
        write_audit(
            actor=prefect,
            action=AuditAction.INCIDENT_NOT_SUBSTANTIATED,
            entity_name="IncidentReport",
            record_id=incident.pk,
            at=now,
        )
    return incident


def _decision_basis(sanction, incident, violation, rulebook):
    """Return the baseline, severity and departure rules shown for a sanction.

    The rule trace stored when the advisory was generated is the snapshot the
    Prefect sees on the sanction page, so it is the source of truth for the
    baseline and departure limits. Older or synthetic records without a usable
    snapshot fall back to the current rulebook.
    """
    trace = read_trace(sanction)
    recorded_rulebook = trace.get("rulebook") if isinstance(trace, dict) else None
    recorded_baseline = (
        recorded_rulebook.get("baseline_sanction")
        if isinstance(recorded_rulebook, dict)
        else None
    )
    recorded_input = trace.get("input") if isinstance(trace, dict) else None
    recorded_severity = (
        recorded_input.get("severity") if isinstance(recorded_input, dict) else None
    )

    if recorded_baseline in SanctionClass.values:
        baseline_class = recorded_baseline
        severity = (
            recorded_severity
            if recorded_severity in rulebook.severity_codes
            else incident.offense.severity
        )
    else:
        baseline = policy.baseline_outcome(
            rulebook,
            category=incident.offense.category,
            severity=incident.offense.severity,
            recurrence=violation.recurrence_count,
            year_level=violation.year_level,
        )
        if baseline is None:
            raise WorkflowError("The rulebook has no unique baseline for this violation.")
        baseline_class = baseline.sanction_class
        severity = incident.offense.severity

    departure_rules = policy.departure_rules_from_trace(
        trace, circumstance_codes=rulebook.circumstance_codes
    )
    if departure_rules is None:
        departure_rules = rulebook
    return baseline_class, severity, departure_rules


def finalize_sanction(
    prefect,
    sanction,
    *,
    final_sanction: str,
    circumstances=(),
    justification: str = "",
    service_activity: str | None = None,
    now: datetime | None = None,
    rulebook=None,
) -> Sanction:
    _require_active_role(prefect, Role.PREFECT, "Prefect of Discipline")
    from .rulebook import get_rulebook

    rulebook = rulebook or get_rulebook()
    now = now or timezone.now()
    notice = policy.local_date(now)
    if notice is None:
        raise WorkflowError("The decision time is missing.")

    with transaction.atomic():
        sanction = (
            Sanction.objects.select_for_update()
            .select_related("violation__incident__offense", "violation__incident__student")
            .get(pk=sanction.pk)
        )
        if sanction.status != SanctionStatus.RECOMMENDED:
            raise WorkflowError("Only a recommended sanction can be finalized.")

        violation = sanction.violation
        incident = violation.incident
        baseline_class, severity, departure_rules = _decision_basis(
            sanction, incident, violation, rulebook
        )

        decision = policy.validate_departure(
            departure_rules,
            severity=severity,
            baseline_class=baseline_class,
            final_class=final_sanction,
            circumstances=circumstances,
            justification=justification,
        )
        if not decision.allowed:
            if decision.kind == "invalid_justification":
                raise ValidationError(decision.message)
            raise WorkflowError(decision.message)

        try:
            terms = policy.sanction_terms(
                rulebook,
                sanction_class=final_sanction,
                severity=incident.offense.severity,
                recurrence=violation.recurrence_count,
                effective_from=policy.earliest_suspension_start(notice),
                service_activity=service_activity,
            )
        except policy.PolicyError as error:
            raise WorkflowError(str(error)) from error

        is_override = final_sanction != baseline_class
        sanction.final_sanction = final_sanction
        sanction.decided_by = prefect
        sanction.decided_at = now
        sanction.status = SanctionStatus.FINALIZED
        sanction.override_reason = (justification.strip() or None) if is_override else None
        for field, value in terms.items():
            setattr(sanction, field, value)
        sanction.save(
            update_fields=[
                "final_sanction",
                "decided_by",
                "decided_at",
                "status",
                "override_reason",
                "required_hours",
                "service_activity",
                "suspension_days",
                "effective_from",
            ]
        )
        write_audit(
            actor=prefect,
            action=(
                AuditAction.DECISION_OVERRIDDEN if is_override else AuditAction.DECISION_APPROVED
            ),
            entity_name="Sanction",
            record_id=sanction.pk,
            at=now,
        )
        refresh_standing(incident.student)
    return sanction
