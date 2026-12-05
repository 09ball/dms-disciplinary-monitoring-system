from django import forms
from django.utils import timezone

from adjudication.rulebook import get_rulebook

from .models import Offense

DATETIME_LOCAL_FORMAT = "%Y-%m-%dT%H:%M"
DATETIME_INPUT_FORMATS = [DATETIME_LOCAL_FORMAT, "%Y-%m-%dT%H:%M:%S"]


def _offense_choices():
    rulebook = get_rulebook()
    groups: dict[str, list[tuple[int, str]]] = {}
    for offense in Offense.objects.order_by("handbook_section"):
        try:
            code = rulebook.offense_for_section(offense.handbook_section).code
        except KeyError:
            code = offense.handbook_section
        label = f"{code} · {offense.offense_name} ({offense.get_severity_display()})"
        groups.setdefault(offense.get_category_display(), []).append((offense.pk, label))
    return [("", "Select an offense")] + [(group, options) for group, options in groups.items()]


class IncidentReportForm(forms.Form):

    student_number = forms.CharField(max_length=20, strip=True)
    offense = forms.TypedChoiceField(
        coerce=int, empty_value=None, choices=(), widget=forms.Select(attrs={"class": "form-select"})
    )
    incident_datetime = forms.DateTimeField(
        input_formats=DATETIME_INPUT_FORMATS,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local", "class": "form-control"}, format=DATETIME_LOCAL_FORMAT),
    )
    location = forms.CharField(max_length=200, strip=True)
    description = forms.CharField(max_length=4000, strip=True, widget=forms.Textarea(attrs={"rows": 5}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["offense"].choices = _offense_choices()
        if not self.is_bound and "incident_datetime" not in self.initial:
            self.initial["incident_datetime"] = timezone.localtime().replace(second=0, microsecond=0)

    def clean_offense(self):
        return Offense.objects.get(pk=self.cleaned_data["offense"])
