from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render

from .models import Role

ROLE_LANDING = {
    Role.REPORTER: "incidents:reporter_home",
    Role.PREFECT: "adjudication:home",
    Role.STUDENT: "students:home",
    Role.CLEARANCE: "clearance:lookup",
    Role.ADMIN: "admin:index",
}

class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

def home(request):
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    landing = ROLE_LANDING.get(request.user.role)
    if landing:
        return redirect(landing)
    return render(request, "accounts/portal_unavailable.html", {"role_label": request.user.get_role_display()})
