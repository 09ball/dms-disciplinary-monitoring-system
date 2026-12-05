from django.urls import path

from . import views

app_name = "students"

urlpatterns = [
    path("", views.student_home, name="home"),
    path("sanctions/<int:sanction_id>/appeal/", views.appeal_create, name="appeal_create"),
]
