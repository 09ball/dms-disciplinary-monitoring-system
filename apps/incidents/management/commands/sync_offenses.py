from django.core.management.base import BaseCommand

from incidents.catalog import sync_offenses


class Command(BaseCommand):
    help = "Load the offense catalog from the rulebook (handbook_rules.json) into the database. Safe to repeat."

    def handle(self, *args, **options):
        result = sync_offenses()
        self.stdout.write(
            f"Offense catalog: {result.created} created, {result.updated} updated, {result.unchanged} unchanged."
        )
        if result.orphaned:
            self.stdout.write(
                self.style.WARNING(f"Not in the rulebook any more (kept): {', '.join(result.orphaned)}")
            )
