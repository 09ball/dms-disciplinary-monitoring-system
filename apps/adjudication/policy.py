from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.utils import timezone

from .models import COMMUNITY_SERVICE_HOURS, SUSPENSION_DAYS, SanctionClass
from .rulebook import BaselineRule, Parameter, Rulebook

CLASS_ORDER = {
    SanctionClass.WARNING: 0,
    SanctionClass.COMMUNITY_SERVICE: 1,
    SanctionClass.SUSPENSION: 2,
    SanctionClass.DISMISSAL: 3,
}
CLASS_BY_ORDER = {order: name for name, order in CLASS_ORDER.items()}

APPEAL_WINDOW_DAYS = 10
COMMUNITY_SERVICE_DEADLINE_DAYS = 60
SUSPENSION_EARLIEST_START_DAYS = APPEAL_WINDOW_DAYS + 1

LADDER = {
    SanctionClass.WARNING: 0,
    (SanctionClass.COMMUNITY_SERVICE, 15): 1,
    (SanctionClass.COMMUNITY_SERVICE, 30): 2,
    (SanctionClass.COMMUNITY_SERVICE, 45): 3,
    (SanctionClass.SUSPENSION, 3): 4,
    (SanctionClass.SUSPENSION, 5): 5,
    (SanctionClass.SUSPENSION, 10): 6,
    SanctionClass.DISMISSAL: 7,
}


class PolicyError(Exception):
    pass


@dataclass(frozen=True)
class BaselineOutcome:
    sanction_class: str
    rule_id: str
    section: str
    parameter_id: str | None = None
    required_hours: int | None = None
    suspension_days: int | None = None


@dataclass(frozen=True)
class DecisionPolicy:
    allowed: bool
    kind: str
    message: str


@dataclass(frozen=True)
class DepartureRules:
    """The departure policy frozen into a sanction's recorded rule trace.

    ``validate_departure`` only reads these values, so supplying them from the
    trace keeps finalization aligned with the baseline and limits the Prefect
    was shown even after the current rulebook changes.
    """

    departure_reason_required: bool = True
    departure_limits: tuple[dict, ...] = ()
    circumstance_codes: tuple[str, ...] = ()


def departure_rules_from_trace(trace, *, circumstance_codes=()) -> DepartureRules | None:
    rulebook_trace = trace.get("rulebook") if isinstance(trace, dict) else None
    if not isinstance(rulebook_trace, dict):
        return None
    recorded = rulebook_trace.get("departure_policy")
    if not isinstance(recorded, dict) or not recorded:
        return None

    justification = recorded.get("justification")
    reason_required = True
    if isinstance(justification, dict):
        reason_required = bool(justification.get("required", True))

    raw_limits = recorded.get("limits")
    limits: tuple[dict, ...] = ()
    if isinstance(raw_limits, list):
        limits = tuple(dict(item) for item in raw_limits if isinstance(item, dict))

    return DepartureRules(
        departure_reason_required=reason_required,
        departure_limits=limits,
        circumstance_codes=tuple(circumstance_codes),
    )


def class_rank(sanction_class: str) -> int:
    try:
        return CLASS_ORDER[sanction_class]
    except KeyError as error:
        raise PolicyError(f"Unknown sanction class: {sanction_class!r}") from error


def class_at_rank(rank: int) -> str:
    try:
        return CLASS_BY_ORDER[rank]
    except KeyError as error:
        raise PolicyError(f"No sanction class at rank {rank}") from error


def local_date(value: datetime | date | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    return value


def baseline_outcome(
    rulebook: Rulebook, *, category: str, severity: str, recurrence: int, year_level: int
) -> BaselineOutcome | None:
    rules = rulebook.matching_rules(category, severity, recurrence, year_level)
    if len(rules) != 1:
        return None
    rule: BaselineRule = rules[0]
    parameter: Parameter | None = None
    if rule.sanction_class in (SanctionClass.COMMUNITY_SERVICE, SanctionClass.SUSPENSION):
        parameters = rulebook.parameters_for(rule.sanction_class, severity, recurrence)
        if len(parameters) != 1:
            return None
        parameter = parameters[0]
    return BaselineOutcome(
        sanction_class=rule.sanction_class,
        rule_id=rule.rule_id,
        section=rule.section,
        parameter_id=parameter.param_id if parameter else None,
        required_hours=parameter.required_hours if parameter else None,
        suspension_days=parameter.suspension_days if parameter else None,
    )


def _departure_reason_required(rulebook: Rulebook | None = None) -> bool:
    return getattr(rulebook, "departure_reason_required", True)


def limit_allows(*, severity: str, sanction_class: str, rulebook: Rulebook | None = None) -> bool:
    limits = getattr(rulebook, "departure_limits", None)
    if not limits:
        if severity == "MINOR" and sanction_class == SanctionClass.DISMISSAL:
            return False
        if severity == "GRAVE" and class_rank(sanction_class) < class_rank(SanctionClass.COMMUNITY_SERVICE):
            return False
        return True
    for limit in limits:
        if limit.get("severity") != severity:
            continue
        rule = limit.get("rule", "")
        if rule.startswith("not below "):
            floor = rule[len("not below "):]
            if class_rank(sanction_class) < class_rank(floor):
                return False
        elif rule.startswith("not "):
            forbidden = rule[len("not "):]
            if sanction_class == forbidden:
                return False
    return True


def permitted_class_options(
    *, severity: str, baseline_class: str, rulebook: Rulebook | None = None
) -> list[dict]:
    options = [
        {
            "sanction_class": baseline_class,
            "kind": "baseline",
            "requires": "No written reason is required.",
        }
    ]
    for candidate, _order in sorted(CLASS_ORDER.items(), key=lambda item: item[1]):
        if candidate == baseline_class:
            continue
        if not limit_allows(
            severity=severity, sanction_class=candidate, rulebook=rulebook
        ):
            continue
        options.append(
            {
                "sanction_class": candidate,
                "kind": "override",
                "requires": "A written reason within the section 4.6 limits.",
            }
        )
    return options


def validate_departure(
    rulebook: Rulebook | DepartureRules,
    *,
    severity: str,
    baseline_class: str,
    final_class: str,
    circumstances=(),
    justification: str = "",
) -> DecisionPolicy:
    """Apply the departure policy for a final decision.

    ``rulebook`` may be a live rulebook or a :class:`DepartureRules` snapshot
    recorded with the sanction.
    """
    if final_class not in SanctionClass.values:
        return DecisionPolicy(False, "refused", "Choose one of the four approved sanction classes.")
    if final_class == baseline_class:
        return DecisionPolicy(True, "baseline", "This is the rulebook baseline.")

    text = (justification or "").strip()
    if _departure_reason_required(rulebook) and not text:
        return DecisionPolicy(
            False,
            "invalid_justification",
            "A written reason is required for a decision that departs from the rulebook baseline.",
        )

    if not limit_allows(severity=severity, sanction_class=final_class, rulebook=rulebook):
        if severity == "MINOR":
            return DecisionPolicy(False, "refused", "A Minor offense may not receive Dismissal under section 4.6.")
        return DecisionPolicy(
            False, "refused", "A Grave offense may not be sanctioned below Community Service under section 4.6."
        )

    codes = tuple(code.strip() for code in circumstances if code and code.strip())
    unknown = sorted(set(codes) - set(rulebook.circumstance_codes))
    if unknown:
        return DecisionPolicy(False, "refused", f"Unknown circumstance code(s): {', '.join(unknown)}.")

    return DecisionPolicy(
        True,
        "override",
        "Departure permitted with the written reason and the section 4.6 limits.",
    )


def recommendation_actionability(
    *, severity: str, baseline_class: str, model_class: str | None, rulebook: Rulebook | None = None
) -> dict:
    if model_class is None:
        return {"actionable": False, "kind": "unavailable", "reason": "No model suggestion."}
    if model_class == baseline_class:
        return {"actionable": True, "kind": "baseline", "reason": "Matches the rulebook baseline."}
    if not limit_allows(
        severity=severity, sanction_class=model_class, rulebook=rulebook
    ):
        return {
            "actionable": False,
            "kind": "non_actionable",
            "reason": "Outside the section 4.6 limits, so it cannot be finalized.",
        }
    return {
        "actionable": True,
        "kind": "override",
        "reason": "Permitted with a written reason within the section 4.6 limits.",
    }


def sanction_terms(
    rulebook: Rulebook,
    *,
    sanction_class: str,
    severity: str,
    recurrence: int,
    effective_from: date | None = None,
    service_activity: str | None = None,
) -> dict:
    if sanction_class in (SanctionClass.WARNING, SanctionClass.DISMISSAL):
        return {
            "required_hours": None,
            "service_activity": None,
            "suspension_days": None,
            "effective_from": None,
        }
    parameters = rulebook.parameters_for(sanction_class, severity, recurrence)
    if len(parameters) != 1:
        raise PolicyError(
            f"The rulebook has {len(parameters)} parameter rows for {sanction_class}/{severity}/recurrence {recurrence}."
        )
    parameter = parameters[0]
    if sanction_class == SanctionClass.COMMUNITY_SERVICE:
        activity = (service_activity or "").strip()
        if not activity:
            raise PolicyError("A Community Service sanction needs a service activity.")
        return {
            "required_hours": parameter.required_hours,
            "service_activity": activity,
            "suspension_days": None,
            "effective_from": None,
        }
    if effective_from is None:
        raise PolicyError("A Suspension sanction needs an effective date.")
    return {
        "required_hours": None,
        "service_activity": None,
        "suspension_days": parameter.suspension_days,
        "effective_from": effective_from,
    }


def ladder_value(
    sanction_class: str, *, required_hours: int | None = None, suspension_days: int | None = None
) -> int:
    if sanction_class == SanctionClass.WARNING:
        return LADDER[SanctionClass.WARNING]
    if sanction_class == SanctionClass.DISMISSAL:
        return LADDER[SanctionClass.DISMISSAL]
    if sanction_class == SanctionClass.COMMUNITY_SERVICE:
        key = (SanctionClass.COMMUNITY_SERVICE, required_hours)
        if required_hours not in COMMUNITY_SERVICE_HOURS:
            raise PolicyError(f"{required_hours!r} is not an approved Community Service hours value.")
        return LADDER[key]
    if sanction_class == SanctionClass.SUSPENSION:
        if suspension_days not in SUSPENSION_DAYS:
            raise PolicyError(f"{suspension_days!r} is not an approved Suspension days value.")
        return LADDER[(SanctionClass.SUSPENSION, suspension_days)]
    raise PolicyError(f"Unknown sanction class: {sanction_class!r}")


def notice_date(sanction) -> date | None:
    return local_date(sanction.decided_at)


def appeal_last_day(sanction) -> date | None:
    notice = notice_date(sanction)
    return notice + timedelta(days=APPEAL_WINDOW_DAYS) if notice else None


def appeal_window_open(sanction, *, on: date | None = None) -> bool:
    last_day = appeal_last_day(sanction)
    return last_day is not None and (on or timezone.localdate()) <= last_day


def appeal_window_expired(sanction, *, on: date | None = None) -> bool:
    last_day = appeal_last_day(sanction)
    return last_day is not None and (on or timezone.localdate()) > last_day


def is_timely_appeal(sanction, filed_at: datetime) -> bool:
    last_day = appeal_last_day(sanction)
    filed = local_date(filed_at)
    return last_day is not None and filed is not None and filed <= last_day


def stay_days(filed_at: datetime, resolved_at: datetime | None, *, as_of: datetime | None = None) -> int:
    start = local_date(filed_at)
    end = local_date(resolved_at) if resolved_at is not None else local_date(as_of or timezone.now())
    if start is None or end is None or end < start:
        return 0
    return (end - start).days + 1


def earliest_suspension_start(notice: date) -> date:
    return notice + timedelta(days=SUSPENSION_EARLIEST_START_DAYS)


def community_service_deadline(sanction, *, as_of: datetime | None = None) -> date | None:
    notice = notice_date(sanction)
    if notice is None:
        return None
    appeal = getattr(sanction, "appeal", None)
    if appeal is not None and appeal.status == "MODIFIED":
        resolved = local_date(appeal.resolved_at)
        return resolved + timedelta(days=COMMUNITY_SERVICE_DEADLINE_DAYS) if resolved else None
    extra = 0
    if appeal is not None:
        extra = stay_days(appeal.filed_at, appeal.resolved_at, as_of=as_of)
    return notice + timedelta(days=COMMUNITY_SERVICE_DEADLINE_DAYS + extra)
