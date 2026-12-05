from pathlib import Path

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.models import Role
from accounts.permissions import role_required
from students.services import lookup_student, normalize_student_number, student_problem

from .evidence import EvidenceNotFound, content_type_of_stored, get_evidence_store, label_of_stored
from .forms import IncidentReportForm
from .intake import evidence_limits, submit_posted_report
from .models import IncidentReport

reporter_only = role_required(Role.REPORTER)


@reporter_only
def reporter_home(request):
    incidents = IncidentReport.objects.submitted_by(request.user).select_related("student", "offense")
    page = Paginator(incidents, 20).get_page(request.GET.get("page"))
    return render(request, "incidents/reporter_home.html", {"page": page})


@reporter_only
def student_lookup(request):
    number = (request.GET.get("student_number") or "").strip()
    context = {"student_number": number, "record": None, "message": None}
    if number:
        result = lookup_student(number)
        context["record"] = result.record
        context["message"] = student_problem(result)
    return render(request, "incidents/student_lookup.html", context)


@reporter_only
def incident_create(request):
    if request.method == "POST":
        result = submit_posted_report(request)
        if result.incident:
            messages.success(request, "The incident report was submitted.")
            return redirect("incidents:incident_detail", incident_id=result.incident.pk)
        form, errors = result.form, result.errors
    else:
        initial = {"student_number": normalize_student_number(request.GET.get("student_number"))}
        form, errors = IncidentReportForm(initial=initial), {}

    context = {
        "form": form,
        "errors": errors,
        "general_errors": errors.get("__all__", []),
        "limits": evidence_limits(),
    }
    return render(request, "incidents/incident_form.html", context)


def _own_incident(request, incident_id):
    queryset = IncidentReport.objects.submitted_by(request.user).select_related("student", "offense")
    return get_object_or_404(queryset, pk=incident_id)


@reporter_only
def incident_detail(request, incident_id):
    incident = _own_incident(request, incident_id)
    files = [
        {"index": index, "label": label_of_stored(path)}
        for index, path in enumerate(incident.evidence_paths)
    ]
    return render(request, "incidents/incident_detail.html", {"incident": incident, "files": files})


@reporter_only
def evidence_download(request, incident_id, index):
    incident = _own_incident(request, incident_id)
    paths = incident.evidence_paths
    if index >= len(paths):
        raise Http404("No such evidence file.")
    try:
        handle = get_evidence_store().open(paths[index])
    except EvidenceNotFound as error:
        raise Http404("No such evidence file.") from error
    extension = Path(paths[index]).suffix
    response = FileResponse(
        handle,
        as_attachment=True,
        filename=f"incident-{incident.pk}-evidence-{index + 1}{extension}",
        content_type=content_type_of_stored(paths[index]),
    )
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "sandbox"
    return response
