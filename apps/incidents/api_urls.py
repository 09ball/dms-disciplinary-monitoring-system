from django.urls import path

from . import api

urlpatterns = [
    path("incidents", api.incident_create, name="api_incident_create"),
    path("incidents/<int:incident_id>", api.incident_detail, name="api_incident_detail"),
]
