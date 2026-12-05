from django.urls import path

from . import api

urlpatterns = [
    path("clearance/<str:student_id>", api.clearance_standing, name="api_clearance_standing"),
]
