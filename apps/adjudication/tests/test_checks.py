import json
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from adjudication.checks import check_rulebook
from adjudication.rulebook import get_rulebook


class RulebookStartupCheckTests(SimpleTestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name)
        with open(settings.MODEL_STORE_DIR / "handbook_rules.json", encoding="utf-8") as shipped:
            self.data = json.load(shipped)
        get_rulebook.cache_clear()
        self.addCleanup(get_rulebook.cache_clear)

    def ids(self, *, text=None, write=True):
        if write:
            (self.store / "handbook_rules.json").write_text(text if text is not None else json.dumps(self.data), encoding="utf-8")
        with override_settings(MODEL_STORE_DIR=self.store):
            get_rulebook.cache_clear()
            return [message.id for message in check_rulebook(None)]

    def test_the_shipped_rulebook_passes(self):
        self.assertEqual([m.id for m in check_rulebook(None)], [])

    def test_a_missing_rulebook_is_an_error(self):
        self.assertEqual(self.ids(write=False), ["adjudication.E001"])

    def test_a_corrupt_file_is_an_error(self):
        self.assertEqual(self.ids(text="{not json"), ["adjudication.E001"])

    def test_a_structurally_defective_rulebook_is_an_error(self):
        self.data["offenses"][1]["code"] = self.data["offenses"][0]["code"]
        self.assertEqual(self.ids(), ["adjudication.E001"])

    def test_a_calendar_that_disagrees_with_the_application_time_zone_is_an_error(self):
        self.data["calendar"]["timezone"] = "UTC"
        self.assertEqual(self.ids(), ["adjudication.E002"])

    def test_rules_that_overlap_or_leave_a_gap_are_an_error(self):
        overlapping = json.loads(json.dumps(self.data))
        duplicate = dict(overlapping["baseline_rules"][0], rule_id="R-DUP")
        overlapping["baseline_rules"].append(duplicate)
        self.data = overlapping
        self.assertEqual(self.ids(), ["adjudication.E003"])

        gap = json.loads((settings.MODEL_STORE_DIR / "handbook_rules.json").read_text(encoding="utf-8"))
        gap["baseline_rules"] = [r for r in gap["baseline_rules"] if r["rule_id"] != "R-GRV-1"]
        self.data = gap
        self.assertEqual(self.ids(), ["adjudication.E003"])
