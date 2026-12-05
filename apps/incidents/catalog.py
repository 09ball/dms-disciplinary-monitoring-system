from dataclasses import dataclass

from django.db import transaction

from adjudication.rulebook import get_rulebook

from .models import Offense


@dataclass(frozen=True)
class SyncResult:
    created: int
    updated: int
    unchanged: int
    orphaned: tuple[str, ...]


def sync_offenses() -> SyncResult:
    rulebook = get_rulebook()
    created = updated = unchanged = 0
    with transaction.atomic():
        existing = {o.handbook_section: o for o in Offense.objects.all()}
        for entry in rulebook.offenses:
            wanted = {"offense_name": entry.name, "category": entry.category, "severity": entry.severity}
            offense = existing.get(entry.section)
            if offense is None:
                Offense.objects.create(handbook_section=entry.section, **wanted)
                created += 1
            elif any(getattr(offense, field) != value for field, value in wanted.items()):
                for field, value in wanted.items():
                    setattr(offense, field, value)
                offense.save(update_fields=list(wanted))
                updated += 1
            else:
                unchanged += 1
        orphaned = tuple(sorted(set(existing) - {o.section for o in rulebook.offenses}))
    return SyncResult(created, updated, unchanged, orphaned)
