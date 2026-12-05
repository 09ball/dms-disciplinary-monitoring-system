from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditAction
from audit.services import write_audit
from students.models import StandingStatus, Student
from students.services import normalize_student_number, refresh_standing


@dataclass(frozen=True)
class ClearanceResult:
    found: bool
    standing: str | None


CLEARANCE_DENIED = "Only an active clearance officer or Registrar may perform clearance lookups."


def _require_clearance(actor) -> None:
    if not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise PermissionDenied(CLEARANCE_DENIED)
    if getattr(actor, "role", None) != Role.CLEARANCE:
        raise PermissionDenied(CLEARANCE_DENIED)


def _require_active_student(actor) -> None:
    if not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise PermissionDenied("Only an active student account may query its own clearance standing.")
    if getattr(actor, "role", None) != Role.STUDENT or getattr(actor, "student", None) is None:
        raise PermissionDenied("Only an active student account may query its own clearance standing.")


def _lookup_number(actor, student_number: str, *, now: datetime | None = None) -> ClearanceResult:
    number = normalize_student_number(student_number)
    if not number:
        return ClearanceResult(found=False, standing=None)
    student = Student.objects.only("student_id", "student_number", "standing_status").filter(
        student_number=number
    ).first()
    if student is None:
        return ClearanceResult(found=False, standing=None)
    write_audit(
        actor=actor,
        action=AuditAction.CLEARANCE_QUERIED,
        entity_name="Student",
        record_id=student.pk,
        at=now or timezone.now(),
    )
    refresh_standing(student)
    standing = student.standing_status
    if standing not in StandingStatus.values:
        return ClearanceResult(found=True, standing=None)
    return ClearanceResult(found=True, standing=standing)


def lookup_clearance(actor, student_number: str, *, now: datetime | None = None) -> ClearanceResult:
    _require_clearance(actor)
    return _lookup_number(actor, student_number, now=now)


def lookup_clearance_for_student(
    actor, student_number: str, *, now: datetime | None = None
) -> ClearanceResult:
    _require_active_student(actor)
    number = normalize_student_number(student_number)
    if number != normalize_student_number(actor.student.student_number):
        raise PermissionDenied("A student may query only their own clearance standing.")
    return _lookup_number(actor, number, now=now)
