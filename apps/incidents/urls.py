from django.urls import path

from . import views

app_name = "incidents"

urlpatterns = [
    path("", views.reporter_home, name="reporter_home"),
    path("students/", views.student_lookup, name="student_lookup"),
    path("incidents/new/", views.incident_create, name="incident_create"),
    path("incidents/<int:incident_id>/", views.incident_detail, name="incident_detail"),
    path("incidents/<int:incident_id>/evidence/<int:index>/", views.evidence_download, name="evidence_download"),
]
