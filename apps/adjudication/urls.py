from django.urls import path

from . import views

app_name = "adjudication"

urlpatterns = [
    path("", views.prefect_home, name="home"),
    path("incidents/<int:incident_id>/", views.case_detail, name="case_detail"),
    path("incidents/<int:incident_id>/evidence/<int:index>/", views.case_evidence, name="case_evidence"),
    path("incidents/<int:incident_id>/substantiate/", views.substantiate, name="substantiate"),
    path("incidents/<int:incident_id>/not-substantiate/", views.not_substantiate, name="not_substantiate"),
    path("sanctions/<int:sanction_id>/", views.sanction_detail, name="sanction_detail"),
    path("sanctions/<int:sanction_id>/finalize/", views.finalize, name="finalize"),
    path("sanctions/<int:sanction_id>/service/", views.service_log_create, name="service_log_create"),
    path("service/<int:log_id>/verify/", views.service_log_verify, name="service_log_verify"),
    path("sanctions/<int:sanction_id>/suspension-served/", views.suspension_served, name="suspension_served"),
    path("appeals/<int:appeal_id>/document/", views.appeal_document, name="appeal_document"),
    path("appeals/<int:appeal_id>/resolve/", views.resolve_appeal_view, name="resolve_appeal"),
]
