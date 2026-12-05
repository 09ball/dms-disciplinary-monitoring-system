import itertools
from datetime import timedelta

from django.utils import timezone

from accounts.models import AccountStatus, Role, UserAccount
from adjudication.models import Sanction, SanctionClass, SanctionStatus, Violation
from appeals.models import Appeal
from incidents.models import IncidentReport, Offense
from monitoring.models import ServiceLog
from students.models import Student

_counter = itertools.count(1)


def make_student(**overrides) -> Student:
    n = next(_counter)
    values = {
        "student_number": f"HSU-2030-{n:04d}",
        "full_name": f"Test Student {n}",
        "program": "BS Testing",
        "year_level": 2,
    }
    values.update(overrides)
    return Student.objects.create(**values)


def make_user(role: str = Role.REPORTER, *, password: str | None = None, status: str | None = None, **overrides) -> UserAccount:
    n = next(_counter)
    if role == Role.STUDENT and "student" not in overrides:
        overrides["student"] = make_student()
    user = UserAccount.objects.create_user(
        overrides.pop("username", f"user{n}"),
        password,
        full_name=overrides.pop("full_name", f"Test User {n}"),
        role=role,
        student=overrides.pop("student", None),
    )
    if status and status != AccountStatus.ACTIVE:
        UserAccount.objects.filter(pk=user.pk).update(status=status)
        user.refresh_from_db()
    return user


def make_offense(**overrides) -> Offense:
    n = next(_counter)
    values = {
        "handbook_section": f"§9.{n}.1",
        "offense_name": f"Test offense {n}",
        "category": "CD",
        "severity": "MINOR",
    }
    values.update(overrides)
    return Offense.objects.create(**values)


def make_incident(reporter=None, student=None, offense=None, **overrides) -> IncidentReport:
    values = {
        "reported_by": reporter or make_user(Role.REPORTER),
        "student": student or make_student(),
        "offense": offense or make_offense(),
        "incident_datetime": timezone.now() - timedelta(hours=2),
        "location": "Main gate",
        "description": "Test description.",
    }
    values.update(overrides)
    return IncidentReport.objects.create(**values)


def make_violation(incident=None, **overrides) -> Violation:
    values = {"incident": incident or make_incident(), "recurrence_count": 0, "year_level": 2}
    values.update(overrides)
    return Violation.objects.create(**values)


def make_sanction(violation=None, **overrides) -> Sanction:
    values = {
        "violation": violation or make_violation(),
        "recommended_sanction": SanctionClass.WARNING,
        "model_version": "test-model-0",
        "rule_trace": "{}",
        "status": SanctionStatus.RECOMMENDED,
    }
    values.update(overrides)
    return Sanction.objects.create(**values)


def make_finalized_sanction(*, decided_by=None, final_sanction: str = SanctionClass.WARNING, **overrides) -> Sanction:
    values = {
        "decided_by": decided_by or make_user(Role.PREFECT),
        "final_sanction": final_sanction,
        "status": SanctionStatus.FINALIZED,
        "decided_at": timezone.now(),
    }
    if final_sanction == SanctionClass.COMMUNITY_SERVICE:
        values.update(required_hours=15, service_activity="Library shelving")
    elif final_sanction == SanctionClass.SUSPENSION:
        values.update(suspension_days=3, effective_from=timezone.localdate() + timedelta(days=12))
    values.update(overrides)
    return make_sanction(**values)


def make_appeal(sanction=None, **overrides) -> Appeal:
    values = {"sanction": sanction or make_finalized_sanction(), "reason": "I disagree."}
    values.update(overrides)
    return Appeal.objects.create(**values)


def make_service_log(sanction=None, **overrides) -> ServiceLog:
    values = {
        "sanction": sanction or make_finalized_sanction(final_sanction=SanctionClass.COMMUNITY_SERVICE),
        "service_date": timezone.localdate(),
        "hours_rendered": 2,
    }
    values.update(overrides)
    return ServiceLog.objects.create(**values)
