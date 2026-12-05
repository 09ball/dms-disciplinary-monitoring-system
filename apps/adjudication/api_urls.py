from django.urls import path

from . import api

urlpatterns = [
    path("sanctions/evaluate", api.sanction_evaluate, name="api_sanction_evaluate"),
    path("sanctions/confirm", api.sanction_confirm, name="api_sanction_confirm"),
]
