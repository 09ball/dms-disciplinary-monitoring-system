"""Widen the audit action check constraint for the D5 TC-06 ACCESS_DENIED action.

`ACCESS_DENIED` is a person action (the authenticated account that was refused), so the existing
actor-iff-person constraint from ADR 0002 continues to apply unchanged. The append-only trigger
from migration 0002 is untouched; this migration only replaces the controlled-vocabulary constraint.
"""
from django.db import migrations, models

ACTION_CHOICES = [
    ("INCIDENT_SUBMITTED", "Incident Submitted"),
    ("INCIDENT_SUBSTANTIATED", "Incident Substantiated"),
    ("INCIDENT_NOT_SUBSTANTIATED", "Incident Not Substantiated"),
    ("RECOMMENDATION_GENERATED", "Recommendation Generated"),
    ("DECISION_APPROVED", "Decision Approved"),
    ("DECISION_OVERRIDDEN", "Decision Overridden"),
    ("APPEAL_FILED", "Appeal Filed"),
    ("APPEAL_UPHELD", "Appeal Upheld"),
    ("APPEAL_MODIFIED", "Appeal Modified"),
    ("APPEAL_OVERTURNED", "Appeal Overturned"),
    ("SERVICE_LOGGED", "Service Logged"),
    ("SERVICE_VERIFIED", "Service Verified"),
    ("SERVICE_REJECTED", "Service Rejected"),
    ("SUSPENSION_SERVED", "Suspension Served"),
    ("CLEARANCE_QUERIED", "Clearance Queried"),
    ("CASE_RECORD_VIEWED", "Case Record Viewed"),
    ("ACCESS_DENIED", "Access Denied"),
    ("SYSTEM_WARNING_COMPLETED", "System Warning Completed"),
    ("SYSTEM_DISMISSAL_EFFECTIVE", "System Dismissal Effective"),
]


class Migration(migrations.Migration):

    dependencies = [("audit", "0002_append_only_trigger")]

    operations = [
        migrations.RemoveConstraint(
            model_name="audittrail",
            name="audit_audittrail_action_valid",
        ),
        migrations.AlterField(
            model_name="audittrail",
            name="action",
            field=models.CharField(choices=ACTION_CHOICES, max_length=40),
        ),
        migrations.AddConstraint(
            model_name="audittrail",
            constraint=models.CheckConstraint(
                condition=models.Q(("action__in", [code for code, _ in ACTION_CHOICES])),
                name="audit_audittrail_action_valid",
            ),
        ),
    ]
