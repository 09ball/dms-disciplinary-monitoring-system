from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import TooManyFilesSent

from .evidence import (
    ALLOWED_CONTENT_TYPES,
    ALLOWED_EXTENSIONS,
    EvidenceRejected,
    validate_evidence,
)
from .forms import IncidentReportForm
from .models import IncidentReport
from students.services import lookup_student, student_problem

from .services import IncidentData, SubmissionRejected, submit_incident_report


@dataclass
class IntakeResult:
    incident: IncidentReport | None
    errors: dict[str, list[str]]
    form: IncidentReportForm


def submit_posted_report(request) -> IntakeResult:
    try:
        posted = request.POST
        files = request.FILES.getlist("evidence")
    except TooManyFilesSent:
        too_many = {"evidence": [f"Attach at most {settings.EVIDENCE_MAX_FILES} files."]}
        return IntakeResult(None, too_many, IncidentReportForm())

    form = IncidentReportForm(posted)

    if not form.is_valid():
        errors = {field: list(messages) for field, messages in form.errors.items()}
        try:
            validate_evidence(files)
        except EvidenceRejected as rejected:
            errors["evidence"] = rejected.problems
        number = form.cleaned_data.get("student_number")
        if number and (problem := student_problem(lookup_student(number))):
            errors["student_number"] = [problem]
        return IntakeResult(None, errors, form)

    cleaned = form.cleaned_data
    data = IncidentData(
        student_number=cleaned["student_number"],
        offense=cleaned["offense"],
        incident_datetime=cleaned["incident_datetime"],
        location=cleaned["location"],
        description=cleaned["description"],
    )
    try:
        incident = submit_incident_report(request.user, data, files)
    except SubmissionRejected as rejected:
        return IntakeResult(None, rejected.errors, form)
    return IntakeResult(incident, {}, form)


def evidence_limits() -> dict:
    return {
        "max_files": settings.EVIDENCE_MAX_FILES,
        "max_file_bytes": settings.EVIDENCE_MAX_FILE_BYTES,
        "max_total_bytes": settings.EVIDENCE_MAX_TOTAL_BYTES,
        "allowed_types": ",".join(ALLOWED_CONTENT_TYPES),
        "allowed_extensions": ",".join(ALLOWED_EXTENSIONS),
    }
