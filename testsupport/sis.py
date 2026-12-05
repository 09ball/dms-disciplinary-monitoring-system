from students.sis import SISRecord, SISResult, SISStatus


class FakeSIS:
    def __init__(self, *, unavailable: bool = False):
        self.unavailable = unavailable
        self._students: dict[str, tuple[SISRecord, bool]] = {}
        self.calls: list[str] = []

    def add(self, student_number, *, full_name="Fake Student", program="BS Fake", year_level=2, enrolled=True):
        record = SISRecord(student_number=student_number, full_name=full_name, program=program, year_level=year_level)
        self._students[student_number] = (record, enrolled)
        return self

    def validate_student(self, student_number: str) -> SISResult:
        self.calls.append(student_number)
        if self.unavailable:
            return SISResult(SISStatus.UNAVAILABLE)
        found = self._students.get(student_number)
        if found is None:
            return SISResult(SISStatus.NOT_FOUND)
        record, enrolled = found
        return SISResult(SISStatus.VALID if enrolled else SISStatus.NOT_ENROLLED, record if enrolled else None)
