import logging
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditAction
from audit.services import write_audit
from students.services import lookup_student, record_student, student_problem

from .evidence import EvidenceRejected, EvidenceStore, get_evidence_store, validate_evidence
from .models import IncidentReport, Offense
from .signals import incident_reported

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IncidentData:
    student_number: str
    offense: Offense
    incident_datetime: datetime
    location: str
    description: str


class SubmissionRejected(Exception):

    def __init__(self, errors: dict[str, list[str]]):
        self.errors = errors
        super().__init__(str(errors))


FUTURE_INCIDENT = "The incident time cannot be in the future."


def submit_incident_report(
    reporter,
    data: IncidentData,
    files=(),
    *,
    sis=None,
    store: EvidenceStore | None = None,
    now: datetime | None = None,
) -> IncidentReport:
    if not (reporter.is_active and reporter.role == Role.REPORTER):
        raise PermissionDenied("Only an active reporter may submit incident reports.")

    now = now or timezone.now()
    store = store or get_evidence_store()
    errors: dict[str, list[str]] = {}

    try:
        evidence = validate_evidence(list(files))
    except EvidenceRejected as rejected:
        evidence = []
        errors["evidence"] = rejected.problems

    if data.incident_datetime > now:
        errors["incident_datetime"] = [FUTURE_INCIDENT]

    lookup = lookup_student(data.student_number, sis=sis)
    if problem := student_problem(lookup):
        errors["student_number"] = [problem]

    if errors:
        raise SubmissionRejected(errors)

    stored_paths: list[str] = []
    try:
        with transaction.atomic():
            incident = IncidentReport.objects.create(
                reported_by=reporter,
                student=record_student(lookup.record),
                offense=data.offense,
                incident_datetime=data.incident_datetime,
                location=data.location,
                description=data.description,
            )
            if evidence:
                stored_paths = store.save(incident.pk, evidence)
                incident.evidence_paths = stored_paths
                incident.save(update_fields=["evidence_path"])
            write_audit(
                actor=reporter,
                action=AuditAction.INCIDENT_SUBMITTED,
                entity_name="IncidentReport",
                record_id=incident.pk,
                at=now,
            )
            transaction.on_commit(lambda: _announce(incident))
    except BaseException:
        store.delete(stored_paths)
        raise
    return incident


def _announce(incident: IncidentReport) -> None:
    for receiver, outcome in incident_reported.send_robust(sender=IncidentReport, incident=incident):
        if isinstance(outcome, Exception):
            logger.error("incident.reported receiver %r failed for incident %s: %r", receiver, incident.pk, outcome)
