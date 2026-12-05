import re
from dataclasses import dataclass
from enum import Enum

from django.db.models import Q

from .models import StandingStatus, Student
from .sis import SISClient, SISRecord, SISStatus, get_sis_client

STUDENT_NUMBER_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,19}$")


STUDENT_NOT_FOUND = "No enrolled student found with that number."
SIS_UNAVAILABLE = "The Student Information System is not available right now. Try again later."


class LookupOutcome(str, Enum):
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class StudentLookup:
    outcome: LookupOutcome
    record: SISRecord | None = None


def student_problem(lookup: "StudentLookup") -> str | None:
    if lookup.outcome is LookupOutcome.FOUND:
        return None
    return SIS_UNAVAILABLE if lookup.outcome is LookupOutcome.UNAVAILABLE else STUDENT_NOT_FOUND


def normalize_student_number(raw: str | None) -> str:
    return (raw or "").strip().upper()


def lookup_student(student_number: str | None, *, sis: SISClient | None = None) -> StudentLookup:
    number = normalize_student_number(student_number)
    if not STUDENT_NUMBER_PATTERN.match(number):
        return StudentLookup(LookupOutcome.NOT_FOUND)

    result = (sis or get_sis_client()).validate_student(number)
    if result.status is SISStatus.UNAVAILABLE:
        return StudentLookup(LookupOutcome.UNAVAILABLE)
    if result.status is not SISStatus.VALID:
        return StudentLookup(LookupOutcome.NOT_FOUND)

    record = result.record
    if record is None or record.student_number != number:
        return StudentLookup(LookupOutcome.UNAVAILABLE)
    return StudentLookup(LookupOutcome.FOUND, record)


def refresh_standing(student: Student) -> str:
    from adjudication.models import Sanction, SanctionClass, SanctionStatus

    holds = Sanction.objects.filter(violation__incident__student=student).filter(
        Q(
            final_sanction__in=[SanctionClass.COMMUNITY_SERVICE, SanctionClass.SUSPENSION],
            status=SanctionStatus.FINALIZED,
        )
        | Q(
            final_sanction=SanctionClass.DISMISSAL,
            status__in=[SanctionStatus.FINALIZED, SanctionStatus.EFFECTIVE],
        )
    )
    desired = StandingStatus.PENDING_SANCTION if holds.exists() else StandingStatus.CLEARED
    if student.standing_status != desired:
        Student.objects.filter(pk=student.pk).update(standing_status=desired)
        student.standing_status = desired
    return desired


def record_student(record: SISRecord) -> Student:
    student, _ = Student.objects.update_or_create(
        student_number=record.student_number,
        defaults={"full_name": record.full_name, "program": record.program, "year_level": record.year_level},
    )
    return student
