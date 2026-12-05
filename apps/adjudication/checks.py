from django.conf import settings
from django.core import checks

from .rulebook import RulebookError, get_rulebook


@checks.register()
def check_rulebook(app_configs, **kwargs):
    try:
        rulebook = get_rulebook()
    except (OSError, ValueError, RulebookError) as error:
        return [checks.Error(f"The rulebook could not be loaded: {error}", id="adjudication.E001")]
    if rulebook.timezone != settings.TIME_ZONE:
        return [
            checks.Error(
                f"The rulebook calendar is {rulebook.timezone} but TIME_ZONE is {settings.TIME_ZONE}.",
                hint="Every policy date is taken in the rulebook's time zone (implementation constraint I-3).",
                id="adjudication.E002",
            )
        ]
    coverage = rulebook.verify_coverage()
    if coverage.problems:
        shown = "; ".join(coverage.problems[:3])
        more = f" (and {len(coverage.problems) - 3} more)" if len(coverage.problems) > 3 else ""
        return [
            checks.Error(
                f"The rulebook's rules do not cover every profile exactly once: {shown}{more}.",
                hint="Every category, severity, recurrence and year-level combination must match exactly one rule.",
                id="adjudication.E003",
            )
        ]
    return []
