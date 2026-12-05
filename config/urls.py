from django.contrib import admin
from django.urls import include, path

from accounts.views import home
from config.views import healthz

urlpatterns = [
    path("", home, name="home"),
    path("healthz/", healthz, name="healthz"),
    path("accounts/", include("accounts.urls")),
    path("reporter/", include("incidents.urls")),
    path("prefect/", include("adjudication.urls")),
    path("student/", include("students.urls")),
    path("clearance/", include("clearance.urls")),
    path("api/", include("incidents.api_urls")),
    path("api/", include("adjudication.api_urls")),
    path("api/", include("clearance.api_urls")),
    path("api/", include("appeals.api_urls")),
    path("admin/", admin.site.urls),
]
