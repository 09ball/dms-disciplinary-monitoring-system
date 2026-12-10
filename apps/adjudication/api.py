from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from config.api import ApiBadRequest, int_field, json_error, json_payload, list_field, string_field
from incidents.models import IncidentReport

from .models import Sanction
from .services import WorkflowError, evaluate_incident, finalize_sanction
from .trace import read_trace


@require_POST
@role_required(Role.PREFECT, api=True)
def sanction_evaluate(request):
    try:
        data = json_payload(request)
        incident_id = int_field(data, "incident_id")
    except ApiBadRequest as error:
        return json_error(str(error), 400)
    if incident_id is None:
        return json_error("incident_id is required.", 400)
    try:
        incident = IncidentReport.objects.get(pk=incident_id)
    except IncidentReport.DoesNotExist:
        return json_error("No such incident.", 404)
    try:
        result = evaluate_incident(request.user, incident)
    except WorkflowError as error:
        return json_error(str(error), 409)
    except PermissionDenied:
        return json_error("You do not have permission to do this.", 403)
    sanction = result.sanction
    return JsonResponse(
        {
            "incident_id": result.incident.pk,
            "sanction_id": sanction.pk,
            "status": sanction.status,
            "recommended_sanction": sanction.recommended_sanction,
            "model_version": sanction.model_version,
            "rule_trace": read_trace(sanction),
        }
    )


@require_POST
@role_required(Role.PREFECT, api=True)
def sanction_confirm(request):
    try:
        data = json_payload(request)
        sanction_id = int_field(data, "sanction_id")
        final_sanction = string_field(data, "final_sanction")
        justification = string_field(data, "justification")
        service_activity = string_field(data, "service_activity")
        circumstances = list_field(data, request, "circumstances")
    except ApiBadRequest as error:
        return json_error(str(error), 400)
    if sanction_id is None:
        return json_error("sanction_id is required.", 400)
    if not final_sanction:
        return json_error("final_sanction is required.", 400)
    try:
        sanction = Sanction.objects.get(pk=sanction_id)
    except Sanction.DoesNotExist:
        return json_error("No such sanction.", 404)
    try:
        sanction = finalize_sanction(
            request.user,
            sanction,
            final_sanction=final_sanction,
            circumstances=circumstances,
            justification=justification,
            service_activity=service_activity,
        )
    except WorkflowError as error:
        return json_error(str(error), 409)
    except ValidationError as error:
        return json_error("; ".join(error.messages), 400)
    except PermissionDenied:
        return json_error("You do not have permission to do this.", 403)
    return JsonResponse(
        {
            "sanction_id": sanction.pk,
            "status": sanction.status,
            "final_sanction": sanction.final_sanction,
        }
    )
