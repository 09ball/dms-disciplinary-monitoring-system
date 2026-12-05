from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm

from .models import UserAccount


class UserAccountCreationForm(AdminUserCreationForm):
    class Meta:
        model = UserAccount
        fields = ("username", "full_name", "role", "student", "status")


class UserAccountChangeForm(UserChangeForm):
    class Meta:
        model = UserAccount
        fields = "__all__"


@admin.register(UserAccount)
class UserAccountAdmin(UserAdmin):

    form = UserAccountChangeForm
    add_form = UserAccountCreationForm
    list_display = ("username", "full_name", "role", "status")
    list_filter = ("role", "status")
    search_fields = ("username", "full_name")
    ordering = ("username",)
    filter_horizontal = ()
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Profile", {"fields": ("full_name", "role", "student", "status")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "full_name", "role", "student", "status", "password1", "password2")}),
    )
