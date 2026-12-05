import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from adjudication.advisory import (
    ModelUnavailable,
    artifact_metadata,
    load_advisory_model,
    train_advisory_model,
)
from adjudication.rulebook import RulebookError, get_rulebook


class Command(BaseCommand):
    help = "Train the versioned Decision Tree advisory artifact from model_store/handbook_rules.json."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            default=None,
            help=f"Artifact path (default: {settings.ADVISORY_MODEL_PATH}).",
        )
        parser.add_argument("--max-depth", type=int, default=12, help="Decision tree max depth (default: 12).")
        parser.add_argument("--seed", type=int, default=0, help="Deterministic random seed (default: 0).")
        parser.add_argument("--force", action="store_true", help="Overwrite an existing artifact.")
        parser.add_argument(
            "--check",
            action="store_true",
            help="Only check that the existing artifact matches the current rulebook version.",
        )

    def handle(self, *args, **options):
        output = Path(options["output"]) if options["output"] else Path(settings.ADVISORY_MODEL_PATH)
        if options["check"]:
            self._check(output)
            return

        if output.exists() and not options["force"]:
            raise CommandError(f"{output} already exists; pass --force to replace it.")
        try:
            rulebook = get_rulebook()
        except (OSError, ValueError, RulebookError) as error:
            raise CommandError(f"The rulebook could not be loaded: {error}") from error

        started = time.perf_counter()
        metadata = train_advisory_model(
            output,
            rulebook=rulebook,
            max_depth=options["max_depth"],
            seed=options["seed"],
        )
        elapsed = time.perf_counter() - started
        self.stdout.write(
            self.style.SUCCESS(
                f"Trained {metadata['model_version']} for rulebook {metadata['rulebook_version']} "
                f"on {metadata['training_profile_count']} profiles in {elapsed:.3f}s; "
                f"agreement {metadata['training_agreement']:.3f}."
            )
        )
        self.stdout.write(f"Artifact: {output}")

    def _check(self, output: Path) -> None:
        try:
            metadata = artifact_metadata(output)
        except ModelUnavailable as error:
            raise CommandError(str(error)) from error
        rulebook = get_rulebook()
        if metadata["rulebook_version"] != rulebook.version or metadata.get("rulebook_id") != rulebook.rulebook_id:
            raise CommandError(
                f"Stale artifact: trained for rulebook {metadata.get('rulebook_id')} "
                f"{metadata['rulebook_version']}, current {rulebook.rulebook_id} {rulebook.version}."
            )
        loaded = load_advisory_model(output)
        self.stdout.write(
            self.style.SUCCESS(
                f"{loaded.metadata['model_version']} matches rulebook {rulebook.rulebook_id} "
                f"{rulebook.version} ({loaded.metadata['training_profile_count']} profiles)."
            )
        )
