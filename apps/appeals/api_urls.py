from django.urls import path

from . import api

urlpatterns = [
    path("appeals", api.appeal_create, name="api_appeal_create"),
]
