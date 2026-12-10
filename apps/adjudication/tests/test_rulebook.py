import copy
import json
from collections import Counter

from django.conf import settings
from django.core import checks
from django.test import SimpleTestCase

from adjudication.rulebook import Rulebook, RulebookError, get_rulebook

CELLS = [
    ("CD", "MINOR"), ("CD", "MAJOR"), ("AI", "MAJOR"), ("AI", "GRAVE"),
    ("PR", "MINOR"), ("PR", "MAJOR"), ("PR", "GRAVE"),
    ("SP", "MINOR"), ("SP", "MAJOR"), ("SP", "GRAVE"),
    ("PS", "MAJOR"), ("PS", "GRAVE"),
]

MINOR = {0: "WARNING", 1: "CS:15", 2: "CS:30", 3: "SUS:3"}
AI_MAJOR = {0: "WARNING", 1: "SUS:5", 2: "DISMISSAL"}
GRAVE = {0: "SUS:10", 1: "DISMISSAL"}


def expected_outcome(category: str, severity: str, r: int, year: int) -> str:
    if severity == "MINOR":
        return MINOR[min(r, 3)]
    if (category, severity) == ("AI", "MAJOR"):
        return AI_MAJOR[min(r, 2)]
    if severity == "MAJOR":
        if r == 0:
            return "WARNING" if year == 1 else "CS:30"
        return {1: "SUS:5"}.get(r, "DISMISSAL")
    if (category, severity) == ("SP", "GRAVE"):
        return "DISMISSAL"
    return GRAVE[min(r, 1)]


def outcome_from_rulebook(rb: Rulebook, category: str, severity: str, r: int, year: int) -> str:
    (rule,) = rb.matching_rules(category, severity, r, year)
    if rule.sanction_class == "COMMUNITY_SERVICE":
        (param,) = rb.parameters_for(rule.sanction_class, severity, r)
        return f"CS:{param.required_hours}"
    if rule.sanction_class == "SUSPENSION":
        (param,) = rb.parameters_for(rule.sanction_class, severity, r)
        return f"SUS:{param.suspension_days}"
    return rule.sanction_class


class RulebookCatalogTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rb = get_rulebook()

    def test_it_identifies_itself_as_a_fictional_proposed_policy(self):
        self.assertEqual(self.rb.version, "0.2.3")
        self.assertIn("Fictional policy", self.rb.disclaimer)
        self.assertIn("Not an existing or official university handbook", self.rb.disclaimer)
        self.assertEqual(self.rb.timezone, "Asia/Manila")

    def test_the_catalog_has_nineteen_offenses_in_twelve_cells(self):
        self.assertEqual(len(self.rb.offenses), 19)
        self.assertEqual(sorted({(o.category, o.severity) for o in self.rb.offenses}), sorted(CELLS))

    def test_offense_counts_per_category_and_severity(self):
        self.assertEqual(
            Counter(o.category for o in self.rb.offenses), {"CD": 4, "AI": 3, "PR": 3, "SP": 5, "PS": 4}
        )
        self.assertEqual(Counter(o.severity for o in self.rb.offenses), {"MINOR": 5, "MAJOR": 8, "GRAVE": 6})

    def test_an_offense_is_found_by_its_handbook_section(self):
        offense = self.rb.offense_for_section("§3.2.1")
        self.assertEqual((offense.code, offense.name, offense.category, offense.severity), ("AI-01", "Cheating", "AI", "MAJOR"))
        with self.assertRaises(KeyError):
            self.rb.offense_for_section("§9.9.9")

    def test_the_timezone_matches_the_one_configured_for_the_application(self):
        self.assertEqual(self.rb.timezone, settings.TIME_ZONE)
        self.assertEqual([m for m in checks.run_checks() if m.id.startswith("adjudication.")], [])


class BaselinePolicyTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rb = get_rulebook()

    def test_all_528_profiles_match_exactly_one_rule_with_the_approved_outcome(self):
        checked = 0
        for category, severity in CELLS:
            for r in range(0, 11):
                for year in (1, 2, 3, 4):
                    with self.subTest(category=category, severity=severity, r=r, year=year):
                        self.assertEqual(
                            outcome_from_rulebook(self.rb, category, severity, r, year),
                            expected_outcome(category, severity, r, year),
                        )
                    checked += 1
        self.assertEqual(checked, self.rb.verify_coverage().profile_count)
        self.assertEqual(checked, 528)

    def test_the_approved_outcome_totals_by_class(self):
        totals = Counter(
            outcome_from_rulebook(self.rb, c, s, r, y).split(":")[0]
            for c, s in CELLS for r in range(11) for y in (1, 2, 3, 4)
        )
        self.assertEqual(totals, {"WARNING": 20, "CS": 36, "SUS": 128, "DISMISSAL": 344})

    def test_every_rule_is_reachable_and_every_outcome_class_is_produced(self):
        report = self.rb.verify_coverage()
        self.assertEqual(report.problems, [])
        self.assertEqual(report.profile_count, 528)
        self.assertEqual(len(self.rb.baseline_rules), 14)
        self.assertEqual({r.sanction_class for r in self.rb.baseline_rules},
                         {"WARNING", "COMMUNITY_SERVICE", "SUSPENSION", "DISMISSAL"})

    def test_an_off_baseline_decision_needs_a_written_reason_within_the_hard_limits(self):
        departures = self.rb.departure_policy
        self.assertTrue(departures["justification"]["required"])
        self.assertNotIn("guided", departures)
        self.assertNotIn("exceptional", departures)
        self.assertEqual(
            [(limit["limit_id"], limit["rule"]) for limit in departures["limits"]],
            [("L-1", "not DISMISSAL"), ("L-2", "not below COMMUNITY_SERVICE")],
        )

    def test_the_first_year_provision_only_lowers_non_academic_major_first_offenses(self):
        self.assertEqual(outcome_from_rulebook(self.rb, "PR", "MAJOR", 0, 1), "WARNING")
        self.assertEqual(outcome_from_rulebook(self.rb, "PR", "MAJOR", 0, 2), "CS:30")
        self.assertEqual(
            {outcome_from_rulebook(self.rb, "AI", "MAJOR", 0, y) for y in (1, 2, 3, 4)}, {"WARNING"}
        )


class RulebookValidationTests(SimpleTestCase):

    def data(self):
        with open(settings.MODEL_STORE_DIR / "handbook_rules.json", encoding="utf-8") as f:
            return json.load(f)

    def assert_refused(self, data, fragment):
        with self.assertRaises(RulebookError) as ctx:
            Rulebook(data)
        self.assertIn(fragment, "; ".join(ctx.exception.problems))

    def test_the_shipped_file_is_valid(self):
        Rulebook(self.data())

    def test_a_duplicate_offense_code_is_refused(self):
        data = self.data()
        data["offenses"][1]["code"] = data["offenses"][0]["code"]
        self.assert_refused(data, "Duplicate offense code")

    def test_a_citation_of_an_unknown_section_is_refused(self):
        data = self.data()
        data["baseline_rules"][0]["section"] = "§99.9"
        self.assert_refused(data, "§99.9")

    def test_an_offense_whose_cell_is_in_no_group_is_refused(self):
        data = self.data()
        data["cell_groups"]["AI_MAJOR"] = []
        self.assert_refused(data, "AI:MAJOR")

    def test_a_rule_for_an_unknown_cell_group_or_class_is_refused(self):
        data = self.data()
        data["baseline_rules"][0]["cells"] = "NO_SUCH_GROUP"
        self.assert_refused(data, "NO_SUCH_GROUP")
        data = self.data()
        data["baseline_rules"][0]["class"] = "EXPULSION"
        self.assert_refused(data, "EXPULSION")

    def test_a_parameter_value_the_database_would_reject_is_refused(self):
        data = self.data()
        data["parameters"][0]["required_hours"] = 20
        self.assert_refused(data, "required_hours 20 is not one of")

    def test_a_departure_policy_without_a_required_written_reason_is_refused(self):
        data = self.data()
        data["departures"]["justification"]["required"] = False
        self.assert_refused(data, "a written justification must be required")

    def test_an_empty_appeal_exceptional_prefix_is_refused(self):
        data = self.data()
        data["appeals"]["exceptional_justification_prefix"] = " "
        self.assert_refused(data, "exceptional_justification_prefix must be non-empty text")

    def test_overlapping_rules_are_reported_by_the_coverage_check(self):
        data = self.data()
        duplicate = copy.deepcopy(data["baseline_rules"][0])
        duplicate["rule_id"] = "R-DUP"
        data["baseline_rules"].append(duplicate)
        report = Rulebook(data).verify_coverage()
        self.assertTrue(any("more than one rule" in p for p in report.problems))

    def test_a_gap_in_the_rules_is_reported_by_the_coverage_check(self):
        data = self.data()
        data["baseline_rules"] = [r for r in data["baseline_rules"] if r["rule_id"] != "R-GRV-1"]
        report = Rulebook(data).verify_coverage()
        self.assertTrue(any("no rule" in p for p in report.problems))
