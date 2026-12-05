import json

from django.conf import settings
from django.db import models
from django.db.models import Func, Q, Value
from django.db.models.functions import Left
from django.db.models.lookups import Exact


class IsJson(Func):

    function = "ISJSON"
    output_field = models.IntegerField()


class Category(models.TextChoices):
    CONDUCT_DECORUM = "CD", "Conduct & Decorum"
    ACADEMIC_INTEGRITY = "AI", "Academic Integrity"
    PROPERTY = "PR", "Property"
    SAFETY_PROHIBITED = "SP", "Safety & Prohibited Items"
    AGAINST_PERSONS = "PS", "Offenses Against Persons"


class Severity(models.TextChoices):
    MINOR = "MINOR", "Minor"
    MAJOR = "MAJOR", "Major"
    GRAVE = "GRAVE", "Grave"


class IncidentStatus(models.TextChoices):
    UNDER_REVIEW = "UNDER_REVIEW", "Under review"
    SUBSTANTIATED = "SUBSTANTIATED", "Substantiated"
    NOT_SUBSTANTIATED = "NOT_SUBSTANTIATED", "Not substantiated"


class Offense(models.Model):

    offense_id = models.AutoField(primary_key=True)
    handbook_section = models.CharField(max_length=20, unique=True)
    offense_name = models.CharField(max_length=150)
    category = models.CharField(max_length=2, choices=Category.choices)
    severity = models.CharField(max_length=10, choices=Severity.choices)

    class Meta:
        ordering = ["handbook_section"]
        constraints = [
            models.CheckConstraint(
                condition=Q(category__in=Category.values), name="incidents_offense_category_valid"
            ),
            models.CheckConstraint(
                condition=Q(severity__in=Severity.values), name="incidents_offense_severity_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.handbook_section} {self.offense_name}"


class IncidentReportQuerySet(models.QuerySet):
    def submitted_by(self, user):
        return self.filter(reported_by=user)


class IncidentReport(models.Model):
    incident_id = models.AutoField(primary_key=True)
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        db_column="reported_by",
        related_name="reported_incidents",
    )
    student = models.ForeignKey("students.Student", on_delete=models.PROTECT, related_name="incident_reports")
    offense = models.ForeignKey(Offense, on_delete=models.PROTECT, related_name="incident_reports")
    incident_datetime = models.DateTimeField()
    location = models.CharField(max_length=200)
    description = models.TextField()
    evidence_path = models.TextField(default="[]")
    status = models.CharField(max_length=20, choices=IncidentStatus.choices, default=IncidentStatus.UNDER_REVIEW)

    objects = IncidentReportQuerySet.as_manager()

    class Meta:
        ordering = ["-incident_id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=IncidentStatus.values), name="incidents_incidentreport_status_valid"
            ),
            models.CheckConstraint(
                condition=Exact(IsJson("evidence_path"), 1) & Exact(Left("evidence_path", 1), Value("[")),
                name="incidents_incidentreport_evidence_path_is_json_list",
            ),
        ]

    def __str__(self) -> str:
        return f"Incident {self.incident_id}"

    @property
    def evidence_paths(self) -> list[str]:
        paths = json.loads(self.evidence_path or "[]")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise ValueError(f"Incident {self.incident_id} has a malformed evidence_path value.")
        return paths

    @evidence_paths.setter
    def evidence_paths(self, paths) -> None:
        self.evidence_path = json.dumps(list(paths))
