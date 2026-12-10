from pathlib import Path

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from appeals.evidence import AppealDocumentNotFound, get_appeal_document_store
from appeals.models import Appeal, AppealStatus
from appeals.services import AppealError, resolve_appeal
from audit.models import AuditAction
from audit.services import write_audit
from incidents.evidence import EvidenceNotFound, content_type_of_stored, get_evidence_store, label_of_stored
from incidents.models import IncidentReport
from monitoring.models import ServiceLog, VerificationStatus
from monitoring.services import (
    MonitoringError,
    record_service_log,
    record_suspension_served,
    service_deadline,
    verified_hours,
    verify_service_log,
)

from .models import Sanction, SanctionClass, SanctionStatus, Violation
from .rulebook import get_rulebook
from .services import (
    WorkflowError,
    finalize_sanction,
    not_substantiate_incident,
    substantiate_incident,
)
from .trace import read_trace

prefect_only = role_required(Role.PREFECT)


def _violation_for(incident: IncidentReport) -> Violation | None:
    return Violation.objects.select_related("sanction").filter(incident=incident).first()


@prefect_only
def prefect_home(request):
    context = {
        "under_review": IncidentReport.objects.filter(status="UNDER_REVIEW").select_related(
            "student", "offense"
        ),
        "recommendations": Sanction.objects.filter(status=SanctionStatus.RECOMMENDED).select_related(
            "violation__incident__student", "violation__incident__offense"
        ),
        "appeals": Appeal.objects.filter(status=AppealStatus.PENDING).select_related(
            "sanction__violation__incident__student"
        ),
        "pending_service": ServiceLog.objects.filter(
            verification_status=VerificationStatus.PENDING
        ).select_related("sanction__violation__incident__student"),
    }
    return render(request, "adjudication/prefect_home.html", context)


@prefect_only
def case_detail(request, incident_id):
    incident = get_object_or_404(
        IncidentReport.objects.select_related("student", "offense", "reported_by"), pk=incident_id
    )
    violation = _violation_for(incident)
    sanction = violation.sanction if violation else None
    write_audit(
        actor=request.user,
        action=AuditAction.CASE_RECORD_VIEWED,
        entity_name="IncidentReport",
        record_id=incident.pk,
        at=timezone.now(),
    )
    files = [
        {"index": index, "label": label_of_stored(path)}
        for index, path in enumerate(incident.evidence_paths)
    ]
    return render(
        request,
        "adjudication/case_detail.html",
        {"incident": incident, "violation": violation, "sanction": sanction, "files": files},
    )


@prefect_only
def case_evidence(request, incident_id, index):
    incident = get_object_or_404(IncidentReport, pk=incident_id)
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


@prefect_only
def appeal_document(request, appeal_id):
    appeal = get_object_or_404(Appeal, pk=appeal_id)
    if not appeal.document_path:
        raise Http404("No proof document is attached.")
    try:
        handle = get_appeal_document_store().open(appeal.document_path)
    except AppealDocumentNotFound as error:
        raise Http404("No proof document is attached.") from error
    extension = Path(appeal.document_path).suffix
    response = FileResponse(
        handle,
        as_attachment=True,
        filename=f"appeal-{appeal.pk}-document{extension}",
        content_type=content_type_of_stored(appeal.document_path),
    )
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "sandbox"
    return response


@require_POST
@prefect_only
def substantiate(request, incident_id):
    incident = get_object_or_404(IncidentReport, pk=incident_id)
    try:
        result = substantiate_incident(request.user, incident)
    except WorkflowError as error:
        messages.error(request, str(error))
        return redirect("adjudication:case_detail", incident_id=incident.pk)
    messages.success(request, "The incident was substantiated and an advisory was recorded.")
    return redirect("adjudication:sanction_detail", sanction_id=result.sanction.pk)


@require_POST
@prefect_only
def not_substantiate(request, incident_id):
    incident = get_object_or_404(IncidentReport, pk=incident_id)
    try:
        not_substantiate_incident(request.user, incident)
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The incident was found not substantiated.")
    return redirect("adjudication:case_detail", incident_id=incident.pk)


@prefect_only
def sanction_detail(request, sanction_id):
    sanction = get_object_or_404(
        Sanction.objects.select_related(
            "violation__incident__student",
            "violation__incident__offense",
            "decided_by",
        ),
        pk=sanction_id,
    )
    trace = read_trace(sanction)
    rulebook = get_rulebook()
    appeal = Appeal.objects.filter(sanction=sanction).first()
    return render(
        request,
        "adjudication/sanction_detail.html",
        {
            "sanction": sanction,
            "trace": trace,
            "recommendation": trace.get("recommendation", {}),
            "model": trace.get("model", {}),
            "rulebook_trace": trace.get("rulebook", {}),
            "class_labels": dict(SanctionClass.choices),
            "circumstances": rulebook.circumstances,
            "sanction_classes": SanctionClass.choices,
            "appeal": appeal,
            "appeal_statuses": AppealStatus.choices,
            "verified_hours_value": verified_hours(sanction),
            "service_deadline_value": service_deadline(sanction),
        },
    )


@require_POST
@prefect_only
def finalize(request, sanction_id):
    sanction = get_object_or_404(Sanction, pk=sanction_id)
    try:
        finalize_sanction(
            request.user,
            sanction,
            final_sanction=request.POST.get("final_sanction", ""),
            circumstances=request.POST.getlist("circumstances"),
            justification=request.POST.get("justification", ""),
            service_activity=request.POST.get("service_activity", ""),
        )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The sanction was finalized and the student's standing was refreshed.")
    return redirect("adjudication:sanction_detail", sanction_id=sanction.pk)


@require_POST
@prefect_only
def resolve_appeal_view(request, appeal_id):
    appeal = get_object_or_404(Appeal, pk=appeal_id)
    def integer(name):
        value = (request.POST.get(name) or "").strip()
        if not value:
            return None
        try:
            return int(value)
        except ValueError:
            raise AppealError(f"{name.replace('_', ' ').capitalize()} must be a whole number.")

    try:
        resolve_appeal(
            request.user,
            appeal,
            outcome=request.POST.get("outcome", ""),
            resolution=request.POST.get("resolution", ""),
            new_sanction_class=request.POST.get("new_sanction_class") or None,
            required_hours=integer("required_hours"),
            suspension_days=integer("suspension_days"),
            service_activity=request.POST.get("service_activity", ""),
        )
    except (AppealError, ValueError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The appeal outcome was recorded.")
    return redirect("adjudication:sanction_detail", sanction_id=appeal.sanction_id)


@require_POST
@prefect_only
def service_log_create(request, sanction_id):
    sanction = get_object_or_404(Sanction, pk=sanction_id)
    service_date = parse_date((request.POST.get("service_date") or "").strip())
    if service_date is None:
        messages.error(request, "Choose the service date.")
        return redirect("adjudication:sanction_detail", sanction_id=sanction.pk)
    try:
        record_service_log(
            request.user,
            sanction,
            service_date=service_date,
            hours_rendered=request.POST.get("hours_rendered", ""),
            remarks=request.POST.get("remarks", ""),
        )
    except MonitoringError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Service hours were recorded and await verification.")
    return redirect("adjudication:sanction_detail", sanction_id=sanction.pk)


@require_POST
@prefect_only
def service_log_verify(request, log_id):
    log = get_object_or_404(ServiceLog, pk=log_id)
    try:
        verify_service_log(
            request.user, log, approve=(request.POST.get("decision") == "verify")
        )
    except MonitoringError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The service entry was decided.")
    return redirect("adjudication:sanction_detail", sanction_id=log.sanction_id)


@require_POST
@prefect_only
def suspension_served(request, sanction_id):
    sanction = get_object_or_404(Sanction, pk=sanction_id)
    served_on = parse_date((request.POST.get("served_on") or "").strip())
    if served_on is None:
        messages.error(request, "Choose the date the suspension was served.")
        return redirect("adjudication:sanction_detail", sanction_id=sanction.pk)
    try:
        record_suspension_served(request.user, sanction, served_on=served_on)
    except MonitoringError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The suspension was recorded as served.")
    return redirect("adjudication:sanction_detail", sanction_id=sanction.pk)
