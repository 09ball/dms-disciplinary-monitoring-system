from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from adjudication import policy
from adjudication.models import Sanction, SanctionClass
from appeals.intake import submit_posted_appeal
from appeals.models import Appeal
from appeals.services import eligible_for_appeal
from monitoring.services import service_deadline, verified_hours

student_only = role_required(Role.STUDENT)


def _own_student(request):
    student = request.user.student
    if student is None:
        raise PermissionDenied("This account is not linked to a student record.")
    return student


@student_only
def student_home(request):
    student = _own_student(request)
    sanctions = list(
        Sanction.objects.filter(violation__incident__student=student)
        .select_related("violation__incident__offense", "decided_by")
        .order_by("-sanction_id")
    )
    appeals = {appeal.sanction_id: appeal for appeal in Appeal.objects.filter(sanction__in=sanctions)}
    for sanction in sanctions:
        sanction.appeal_record = appeals.get(sanction.pk)
        sanction.verified_hours_value = verified_hours(sanction) if sanction.final_sanction else None
        sanction.service_deadline_value = (
            service_deadline(sanction)
            if sanction.final_sanction == SanctionClass.COMMUNITY_SERVICE
            else None
        )
        sanction.can_appeal = (
            eligible_for_appeal(sanction)
            and sanction.appeal_record is None
            and policy.appeal_window_open(sanction)
        )
    return render(
        request,
        "students/student_home.html",
        {
            "student": student,
            "sanctions": sanctions,
            "appeal_document_max_mb": settings.EVIDENCE_MAX_FILE_BYTES // (1024 * 1024),
        },
    )


@require_POST
@student_only
def appeal_create(request, sanction_id):
    student = _own_student(request)
    sanction = get_object_or_404(
        Sanction.objects.filter(violation__incident__student=student), pk=sanction_id
    )
    result = submit_posted_appeal(request, sanction)
    if result.appeal is None:
        for problems in result.errors.values():
            for problem in problems:
                messages.error(request, problem)
    else:
        messages.success(request, "Your appeal was filed. Enforcement is stayed while it is reviewed.")
    return redirect("students:home")
