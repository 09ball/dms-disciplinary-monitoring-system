import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.conf import settings

from students.models import YEAR_LEVELS

from .models import COMMUNITY_SERVICE_HOURS, SUSPENSION_DAYS, SanctionClass

RECURRENCE_DOMAIN_MAX = 10

RULEBOOK_FILENAME = "handbook_rules.json"


class RulebookError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class Offense:
    code: str
    section: str
    category: str
    severity: str
    name: str
    description: str


@dataclass(frozen=True)
class BaselineRule:
    rule_id: str
    section: str
    cell_group: str
    r_min: int
    r_max: int | None
    years: tuple[int, ...]
    sanction_class: str
    base_rule: str | None


@dataclass(frozen=True)
class Parameter:
    param_id: str
    section: str
    sanction_class: str
    severity: str
    r_min: int
    r_max: int | None
    required_hours: int | None
    suspension_days: int | None


@dataclass(frozen=True)
class CoverageReport:
    profile_count: int
    problems: list[str]


def _in_range(value: int, low: int, high: int | None) -> bool:
    return value >= low and (high is None or value <= high)


def _duplicates(values) -> list:
    seen, dupes = set(), []
    for value in values:
        if value in seen and value not in dupes:
            dupes.append(value)
        seen.add(value)
    return dupes


def _citations(node, path="rulebook"):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "section" and isinstance(value, str):
                yield f"{path}", value
            else:
                yield from _citations(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _citations(item, f"{path}[{index}]")


class Rulebook:
    def __init__(self, data: dict):
        try:
            self._parse(data)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise RulebookError([f"Malformed rulebook: {error!r}"]) from error
        problems = self._validate(data)
        if problems:
            raise RulebookError(problems)

    def _parse(self, data: dict) -> None:
        meta = data["rulebook"]
        self.rulebook_id: str = meta["id"]
        self.version: str = meta["version"]
        self.disclaimer: str = meta["disclaimer"]
        self.timezone: str = data["calendar"]["timezone"]
        self.offenses: tuple[Offense, ...] = tuple(
            Offense(o["code"], o["section"], o["category"], o["severity"], o["name"], o["description"])
            for o in data["offenses"]
        )
        self._groups: dict[str, frozenset[str]] = {
            name: frozenset(cells) for name, cells in data["cell_groups"].items()
        }
        self.baseline_rules: tuple[BaselineRule, ...] = tuple(
            BaselineRule(
                r["rule_id"], r["section"], r["cells"], r["r"][0], r["r"][1],
                tuple(r["years"]), r["class"], r.get("base_rule"),
            )
            for r in data["baseline_rules"]
        )
        self.parameters: tuple[Parameter, ...] = tuple(
            Parameter(
                p["param_id"], p["section"], p["class"], p["severity"], p["r"][0], p["r"][1],
                p.get("required_hours"), p.get("suspension_days"),
            )
            for p in data["parameters"]
        )
        self._section_ids = [s["id"] for s in data["sections"]]
        self._category_codes = [c["code"] for c in data["categories"]]
        self._severity_codes = [s["code"] for s in data["severities"]]
        self._class_codes = [c["code"] for c in data["sanction_classes"]]
        self._circumstance_codes = [c["code"] for c in data["circumstances"]]
        self.circumstances = tuple(dict(item) for item in data["circumstances"])
        self.departure_policy = dict(data["departures"])
        self.departure_limits = tuple(dict(item) for item in data["departures"]["limits"])
        self.guided_max_class_steps = int(data["departures"]["guided"]["max_class_steps"])
        self.guided_requires_circumstance = bool(data["departures"]["guided"]["requires_circumstance"])
        self.guided_prefix = data["departures"]["guided"]["justification_prefix"]
        self.exceptional_allowed = bool(data["departures"]["exceptional"]["allowed"])
        self.exceptional_prefix = data["departures"]["exceptional"]["justification_prefix"]

    @property
    def category_codes(self) -> tuple[str, ...]:
        return tuple(self._category_codes)

    @property
    def severity_codes(self) -> tuple[str, ...]:
        return tuple(self._severity_codes)

    @property
    def sanction_class_codes(self) -> tuple[str, ...]:
        return tuple(self._class_codes)

    @property
    def circumstance_codes(self) -> tuple[str, ...]:
        return tuple(self._circumstance_codes)

    def _validate(self, data: dict) -> list[str]:
        problems: list[str] = []
        sections = set(self._section_ids)

        for name, values in (
            ("section", self._section_ids),
            ("category", self._category_codes),
            ("severity", self._severity_codes),
            ("sanction class", self._class_codes),
            ("circumstance", self._circumstance_codes),
            ("offense code", [o.code for o in self.offenses]),
            ("offense section", [o.section for o in self.offenses]),
            ("rule id", [r.rule_id for r in self.baseline_rules]),
            ("parameter id", [p.param_id for p in self.parameters]),
        ):
            for dupe in _duplicates(values):
                problems.append(f"Duplicate {name}: {dupe}")

        for where, cited in _citations(data):
            if cited not in sections:
                problems.append(f"{where} cites unknown section {cited}")

        offense_cells = set()
        for offense in self.offenses:
            if offense.category not in self._category_codes:
                problems.append(f"Offense {offense.code} has unknown category {offense.category}")
            if offense.severity not in self._severity_codes:
                problems.append(f"Offense {offense.code} has unknown severity {offense.severity}")
            cell = f"{offense.category}:{offense.severity}"
            offense_cells.add(cell)
            groups_with_cell = [name for name, cells in self._groups.items() if cell in cells]
            if len(groups_with_cell) != 1:
                problems.append(
                    f"Offense {offense.code} ({cell}) belongs to {len(groups_with_cell)} cell groups, not exactly one"
                )
        for name, cells in self._groups.items():
            for cell in cells - offense_cells:
                problems.append(f"Cell group {name} lists {cell}, which no offense uses")

        rule_ids = {r.rule_id for r in self.baseline_rules}
        for rule in self.baseline_rules:
            if rule.cell_group not in self._groups:
                problems.append(f"Rule {rule.rule_id} uses unknown cell group {rule.cell_group}")
            if rule.sanction_class not in self._class_codes:
                problems.append(f"Rule {rule.rule_id} uses unknown sanction class {rule.sanction_class}")
            if rule.r_min < 0 or (rule.r_max is not None and rule.r_max < rule.r_min):
                problems.append(f"Rule {rule.rule_id} has an invalid recurrence range")
            if not rule.years or not set(rule.years) <= set(YEAR_LEVELS):
                problems.append(f"Rule {rule.rule_id} has invalid year levels {list(rule.years)}")
            if rule.base_rule is not None and rule.base_rule not in rule_ids:
                problems.append(f"Rule {rule.rule_id} refers to unknown base rule {rule.base_rule}")

        for param in self.parameters:
            if param.severity not in self._severity_codes:
                problems.append(f"Parameter {param.param_id} has unknown severity {param.severity}")
            if param.sanction_class == SanctionClass.COMMUNITY_SERVICE:
                if param.required_hours not in COMMUNITY_SERVICE_HOURS or param.suspension_days is not None:
                    problems.append(
                        f"Parameter {param.param_id}: required_hours {param.required_hours} is not one of {COMMUNITY_SERVICE_HOURS}"
                    )
            elif param.sanction_class == SanctionClass.SUSPENSION:
                if param.suspension_days not in SUSPENSION_DAYS or param.required_hours is not None:
                    problems.append(
                        f"Parameter {param.param_id}: suspension_days {param.suspension_days} is not one of {SUSPENSION_DAYS}"
                    )
            else:
                problems.append(f"Parameter {param.param_id} is for {param.sanction_class}, which has no parameters")

        if self.guided_max_class_steps < 0:
            problems.append("Departures: guided.max_class_steps cannot be negative")
        for prefix_name, prefix in (
            ("guided.justification_prefix", self.guided_prefix),
            ("exceptional.justification_prefix", self.exceptional_prefix),
        ):
            if not isinstance(prefix, str) or not prefix.strip():
                problems.append(f"Departures: {prefix_name} must be non-empty text")
        if not self.exceptional_allowed:
            problems.append("Departures: the exceptional pathway is disabled but this POC requires it")
        known_classes = set(self._class_codes)
        for limit in self.departure_limits:
            if limit.get("severity") not in self._severity_codes:
                problems.append(f"Departure limit {limit.get('limit_id')} has unknown severity {limit.get('severity')}")
            rule = limit.get("rule", "")
            if rule.startswith("not below "):
                target = rule[len("not below "):]
            elif rule.startswith("not "):
                target = rule[len("not "):]
            else:
                problems.append(f"Departure limit {limit.get('limit_id')} is not understood: {rule!r}")
                continue
            if target not in known_classes:
                problems.append(f"Departure limit {limit.get('limit_id')} names unknown class {target}")
        return problems

    def offense_for_section(self, section: str) -> Offense:
        for offense in self.offenses:
            if offense.section == section:
                return offense
        raise KeyError(section)

    def matching_rules(self, category: str, severity: str, recurrence: int, year_level: int) -> list[BaselineRule]:
        cell = f"{category}:{severity}"
        return [
            rule
            for rule in self.baseline_rules
            if cell in self._groups[rule.cell_group]
            and _in_range(recurrence, rule.r_min, rule.r_max)
            and year_level in rule.years
        ]

    def parameters_for(self, sanction_class: str, severity: str, recurrence: int) -> list[Parameter]:
        return [
            p
            for p in self.parameters
            if p.sanction_class == sanction_class and p.severity == severity and _in_range(recurrence, p.r_min, p.r_max)
        ]

    def verify_coverage(self) -> CoverageReport:
        problems: list[str] = []
        reached: set[str] = set()
        count = 0
        for category, severity in sorted({(o.category, o.severity) for o in self.offenses}):
            for recurrence in range(RECURRENCE_DOMAIN_MAX + 1):
                for year in YEAR_LEVELS:
                    count += 1
                    label = f"{category}/{severity} r={recurrence} year={year}"
                    rules = self.matching_rules(category, severity, recurrence, year)
                    if not rules:
                        problems.append(f"{label}: no rule matches")
                        continue
                    if len(rules) > 1:
                        problems.append(f"{label}: more than one rule matches ({', '.join(r.rule_id for r in rules)})")
                        continue
                    rule = rules[0]
                    reached.add(rule.rule_id)
                    if rule.sanction_class in (SanctionClass.COMMUNITY_SERVICE, SanctionClass.SUSPENSION):
                        found = self.parameters_for(rule.sanction_class, severity, recurrence)
                        if len(found) != 1:
                            problems.append(f"{label}: {len(found)} parameter rows match {rule.sanction_class}")
        for rule in self.baseline_rules:
            if rule.rule_id not in reached:
                problems.append(f"Rule {rule.rule_id} matches no profile")
        return CoverageReport(count, problems)


def load_rulebook(path: Path | str | None = None) -> Rulebook:
    path = Path(path) if path else Path(settings.MODEL_STORE_DIR) / RULEBOOK_FILENAME
    with open(path, encoding="utf-8") as handle:
        return Rulebook(json.load(handle))


@lru_cache(maxsize=1)
def get_rulebook() -> Rulebook:
    return load_rulebook()
