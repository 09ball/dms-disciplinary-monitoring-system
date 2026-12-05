from django.urls import path

from . import views

app_name = "clearance"

urlpatterns = [
    path("", views.lookup, name="lookup"),
]
