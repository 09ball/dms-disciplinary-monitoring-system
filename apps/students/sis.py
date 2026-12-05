import json
import logging
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from django.conf import settings

from .models import YEAR_LEVELS

logger = logging.getLogger(__name__)


class SISStatus(str, Enum):
    VALID = "VALID"
    NOT_FOUND = "NOT_FOUND"
    NOT_ENROLLED = "NOT_ENROLLED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class SISRecord:
    student_number: str
    full_name: str
    program: str
    year_level: int


@dataclass(frozen=True)
class SISResult:
    status: SISStatus
    record: SISRecord | None = None


class SISClient(Protocol):
    def validate_student(self, student_number: str) -> SISResult:
        pass


def _text(value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected non-empty text")
    return value.strip()


class SimulatedSISClient:

    def __init__(self, path):
        self._path = Path(path)

    def validate_student(self, student_number: str) -> SISResult:
        try:
            entries = json.loads(self._path.read_text(encoding="utf-8"))["students"]
            if not isinstance(entries, list):
                raise TypeError("students must be a list")
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("Simulated SIS data is missing or unreadable: %s", self._path)
            return SISResult(SISStatus.UNAVAILABLE)

        for entry in entries:
            if isinstance(entry, dict) and entry.get("student_number") == student_number:
                return self._result_for(student_number, entry)
        return SISResult(SISStatus.NOT_FOUND)

    @staticmethod
    def _result_for(student_number: str, entry: dict) -> SISResult:
        try:
            enrolled = entry["enrolled"]
            if not isinstance(enrolled, bool):
                raise ValueError("enrolled must be true or false")
            if not enrolled:
                return SISResult(SISStatus.NOT_ENROLLED)
            year_level = entry["year_level"]
            if isinstance(year_level, bool) or year_level not in YEAR_LEVELS:
                raise ValueError("unsupported year level")
            record = SISRecord(
                student_number=student_number,
                full_name=_text(entry["full_name"]),
                program=_text(entry["program"]),
                year_level=year_level,
            )
        except (KeyError, ValueError, TypeError) as error:
            logger.warning("Simulated SIS record for %s is malformed: %s", student_number, error)
            return SISResult(SISStatus.UNAVAILABLE)
        return SISResult(SISStatus.VALID, record)


def get_sis_client() -> SISClient:
    return SimulatedSISClient(settings.SIS_SIMULATED_DATA)
