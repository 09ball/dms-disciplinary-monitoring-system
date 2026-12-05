from django.db import models
from django.db.models import Q


YEAR_LEVELS = (1, 2, 3, 4)


class StandingStatus(models.TextChoices):

    CLEARED = "CLEARED", "Cleared"
    PENDING_SANCTION = "PENDING_SANCTION", "Pending Sanction"


class Student(models.Model):

    student_id = models.AutoField(primary_key=True)
    student_number = models.CharField(max_length=20, unique=True)
    full_name = models.CharField(max_length=150)
    program = models.CharField(max_length=150)
    year_level = models.PositiveSmallIntegerField()
    standing_status = models.CharField(
        max_length=20, choices=StandingStatus.choices, default=StandingStatus.CLEARED
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(year_level__gte=min(YEAR_LEVELS), year_level__lte=max(YEAR_LEVELS)),
                name="students_student_year_level_1_to_4",
            ),
            models.CheckConstraint(
                condition=Q(standing_status__in=StandingStatus.values),
                name="students_student_standing_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_number} {self.full_name}"
