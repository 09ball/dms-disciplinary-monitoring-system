from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from accounts.models import Role
from accounts.permissions import role_required
from config.api import json_error

from .services import lookup_clearance, lookup_clearance_for_student


@require_GET
@role_required(Role.CLEARANCE, Role.STUDENT, api=True)
def clearance_standing(request, student_id):
    try:
        if request.user.role == Role.STUDENT:
            result = lookup_clearance_for_student(request.user, student_id)
        else:
            result = lookup_clearance(request.user, student_id)
    except PermissionDenied:
        return json_error("You do not have permission to do this.", 403)
    if not result.found or result.standing is None:
        return json_error("No clearance record found.", 404)
    return JsonResponse({"status": result.standing})
