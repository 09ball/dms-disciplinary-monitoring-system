from django.shortcuts import render

from accounts.models import Role
from accounts.permissions import role_required
from students.services import normalize_student_number

from .services import lookup_clearance

clearance_only = role_required(Role.CLEARANCE)


@clearance_only
def lookup(request):
    number = normalize_student_number(request.GET.get("student_number"))
    result = lookup_clearance(request.user, number) if number else None
    return render(
        request,
        "clearance/lookup.html",
        {"student_number": number, "result": result},
    )
