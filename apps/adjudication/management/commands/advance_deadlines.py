from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from adjudication import policy
from adjudication.models import Sanction, SanctionClass, SanctionStatus
from appeals.models import Appeal
from audit.models import AuditAction
from audit.services import write_audit
from students.services import refresh_standing


class Command(BaseCommand):
    help = "Complete FINALIZED Warnings and make FINALIZED Dismissals effective once the appeal window closes."

    def add_arguments(self, parser):
        parser.add_argument("--now", default=None, help="Override the current instant (ISO 8601, for testing).")
        parser.add_argument("--dry-run", action="store_true", help="Report what would change without writing.")

    def handle(self, *args, **options):
        now = self._parse_now(options["now"])
        today = timezone.localtime(now).date()
        dry_run = options["dry_run"]
        changed = {"WARNING": 0, "DISMISSAL": 0}

        with transaction.atomic():
            sanctions = (
                Sanction.objects.select_for_update()
                .select_related("violation__incident__student")
                .filter(
                    status=SanctionStatus.FINALIZED,
                    final_sanction__in=[SanctionClass.WARNING, SanctionClass.DISMISSAL],
                )
                .order_by("sanction_id")
            )
            for sanction in sanctions:
                if not policy.appeal_window_expired(sanction, on=today):
                    continue
                if self._blocking_appeal(sanction) is not None:
                    continue
                if sanction.final_sanction == SanctionClass.WARNING:
                    new_status = SanctionStatus.COMPLETED
                    action = AuditAction.SYSTEM_WARNING_COMPLETED
                else:
                    new_status = SanctionStatus.EFFECTIVE
                    action = AuditAction.SYSTEM_DISMISSAL_EFFECTIVE
                changed[sanction.final_sanction] += 1
                if dry_run:
                    continue
                sanction.status = new_status
                sanction.save(update_fields=["status"])
                write_audit(
                    actor=None,
                    action=action,
                    entity_name="Sanction",
                    record_id=sanction.pk,
                    at=now,
                )
                refresh_standing(sanction.violation.incident.student)

        prefix = "Would change" if dry_run else "Changed"
        self.stdout.write(
            f"{prefix} {changed[SanctionClass.WARNING]} Warning(s) and "
            f"{changed[SanctionClass.DISMISSAL]} Dismissal(s) as of {today.isoformat()}."
        )

    @staticmethod
    def _parse_now(value: str | None) -> datetime:
        if not value:
            return timezone.now()
        parsed = parse_datetime(value)
        if parsed is None:
            raise CommandError("--now must be an ISO 8601 date-time.")
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
        return parsed

    @staticmethod
    def _blocking_appeal(sanction: Sanction) -> Appeal | None:
        appeal = Appeal.objects.filter(sanction=sanction).first()
        if appeal is None:
            return None
        if policy.is_timely_appeal(sanction, appeal.filed_at):
            return appeal
        return None
