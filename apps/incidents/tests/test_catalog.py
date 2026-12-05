from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from incidents.catalog import sync_offenses
from incidents.models import Offense


class SyncOffensesTests(TestCase):
    def test_the_whole_catalog_is_loaded_from_the_rulebook(self):
        result = sync_offenses()

        self.assertEqual((result.created, result.updated, result.unchanged), (19, 0, 0))
        self.assertEqual(Offense.objects.count(), 19)
        cheating = Offense.objects.get(handbook_section="§3.2.1")
        self.assertEqual((cheating.offense_name, cheating.category, cheating.severity), ("Cheating", "AI", "MAJOR"))
        self.assertEqual(Offense.objects.values("category", "severity").distinct().count(), 12)

    def test_running_it_again_changes_nothing_and_keeps_the_same_rows(self):
        sync_offenses()
        ids = dict(Offense.objects.values_list("handbook_section", "offense_id"))

        result = sync_offenses()

        self.assertEqual((result.created, result.updated, result.unchanged), (0, 0, 19))
        self.assertEqual(dict(Offense.objects.values_list("handbook_section", "offense_id")), ids)

    def test_a_row_that_drifted_from_the_rulebook_is_corrected_in_place(self):
        sync_offenses()
        offense = Offense.objects.get(handbook_section="§3.2.1")
        Offense.objects.filter(pk=offense.pk).update(offense_name="Wrong", severity="MINOR")

        result = sync_offenses()

        self.assertEqual(result.updated, 1)
        offense.refresh_from_db()
        self.assertEqual((offense.offense_name, offense.severity), ("Cheating", "MAJOR"))

    def test_an_offense_missing_from_the_rulebook_is_reported_never_deleted(self):
        Offense.objects.create(handbook_section="§9.9.9", offense_name="Retired", category="CD", severity="MINOR")

        result = sync_offenses()

        self.assertEqual(result.orphaned, ("§9.9.9",))
        self.assertTrue(Offense.objects.filter(handbook_section="§9.9.9").exists())

    def test_the_management_command_reports_what_it_did(self):
        out = StringIO()
        call_command("sync_offenses", stdout=out)
        self.assertIn("19 created", out.getvalue())
