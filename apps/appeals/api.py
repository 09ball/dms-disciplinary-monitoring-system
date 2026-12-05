from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from adjudication.models import Sanction
from config.api import ApiBadRequest, int_field, json_error, json_payload, string_field

from .intake import submit_appeal, submit_posted_appeal


def _own_sanction(request, sanction_id: int) -> Sanction | None:
    return (
        Sanction.objects.filter(
            pk=sanction_id,
            violation__incident__student=getattr(request.user, "student", None),
        )
        .select_related("violation__incident__student")
        .first()
    )


@require_POST
@role_required(Role.STUDENT, api=True)
def appeal_create(request):
    try:
        if request.content_type == "application/json":
            data = json_payload(request)
            sanction_id = int_field(data, "sanction_id")
            reason = string_field(data, "reason")
        else:
            data = request.POST
            sanction_id = int_field(data, "sanction_id")
            reason = None
    except ApiBadRequest as error:
        return json_error(str(error), 400)
    if sanction_id is None:
        return json_error("sanction_id is required.", 400)

    sanction = _own_sanction(request, sanction_id)
    if sanction is None:
        return json_error("No such sanction.", 404)

    try:
        result = (
            submit_appeal(request.user, sanction, reason=reason, documents=[])
            if request.content_type == "application/json"
            else submit_posted_appeal(request, sanction)
        )
    except PermissionDenied:
        return json_error("You do not have permission to do this.", 403)

    if result.appeal is None:
        return JsonResponse({"errors": result.errors}, status=400)
    return JsonResponse(
        {"appeal_id": result.appeal.pk, "status": result.appeal.status}, status=201
    )
