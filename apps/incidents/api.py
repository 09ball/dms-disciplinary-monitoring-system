from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Role
from accounts.permissions import role_required
from audit.models import AuditAction
from audit.services import write_audit
from config.api import json_error

from .intake import submit_posted_report
from .models import IncidentReport


@require_POST
@role_required(Role.REPORTER, api=True)
def incident_create(request):
    result = submit_posted_report(request)
    if result.incident is None:
        return JsonResponse({"errors": result.errors}, status=400)
    incident = result.incident
    return JsonResponse(
        {
            "incident_id": incident.pk,
            "status": incident.status,
            "detail_url": reverse("incidents:incident_detail", args=[incident.pk]),
        },
        status=201,
    )


def _record_denied_access(user, incident_id: int) -> None:
    write_audit(
        actor=user,
        action=AuditAction.ACCESS_DENIED,
        entity_name="IncidentReport",
        record_id=incident_id,
        at=timezone.now(),
    )


def _incident_payload(incident: IncidentReport) -> dict:
    return {
        "incident_id": incident.pk,
        "status": incident.status,
        "student": {
            "student_number": incident.student.student_number,
            "full_name": incident.student.full_name,
        },
        "offense": {
            "handbook_section": incident.offense.handbook_section,
            "name": incident.offense.offense_name,
            "category": incident.offense.category,
            "severity": incident.offense.severity,
        },
        "incident_datetime": incident.incident_datetime.isoformat(),
        "location": incident.location,
        "description": incident.description,
        "evidence_count": len(incident.evidence_paths),
    }


@require_GET
def incident_detail(request, incident_id):
    user = request.user
    if not user.is_authenticated:
        return json_error("Authentication required.", 401)

    if user.role == Role.PREFECT:
        incident = (
            IncidentReport.objects.select_related("student", "offense")
            .filter(pk=incident_id)
            .first()
        )
        if incident is None:
            return json_error("No such incident.", 404)
        return JsonResponse(_incident_payload(incident))

    if user.role == Role.REPORTER:
        incident = (
            IncidentReport.objects.select_related("student", "offense")
            .filter(pk=incident_id, reported_by=user)
            .first()
        )
        if incident is None:
            _record_denied_access(user, incident_id)
            return json_error("You do not have permission to do this.", 403)
        return JsonResponse(_incident_payload(incident))

    _record_denied_access(user, incident_id)
    return json_error("You do not have permission to do this.", 403)
