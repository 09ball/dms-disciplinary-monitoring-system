from __future__ import annotations

import statistics
import time
import uuid
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, UserAccount
from adjudication.models import SanctionClass
from adjudication.rulebook import get_rulebook
from adjudication.services import finalize_sanction, substantiate_incident
from incidents.models import IncidentReport, Offense
from incidents.services import _announce
from incidents.signals import incident_reported
from students.models import Student

TARGET_MS = 500.0


class Command(BaseCommand):
    help = (
        "Measure D5 H-03 average round trips for sanction evaluation and clearance plus the "
        "in-process incident_reported propagation. In-process test-client measurement, not a "
        "production/network benchmark."
    )

    def add_arguments(self, parser):
        parser.add_argument("--iterations", type=int, default=100)
        parser.add_argument("--warmup", type=int, default=10)
        parser.add_argument("--target-ms", type=float, default=TARGET_MS)

    def handle(self, *args, **options):
        iterations = options["iterations"]
        warmup = options["warmup"]
        target_ms = options["target_ms"]
        if iterations < 1 or warmup < 0:
            raise CommandError("--iterations must be at least 1 and --warmup cannot be negative.")

        with transaction.atomic():
            results = self._run(iterations=iterations, warmup=warmup, target_ms=target_ms)
            transaction.set_rollback(True)

        return self._format_report(results, iterations=iterations, warmup=warmup, target_ms=target_ms)

    def _run(self, *, iterations: int, warmup: int, target_ms: float) -> dict:
        suffix = uuid.uuid4().hex[:8].upper()
        prefect = UserAccount.objects.create_user(
            f"d5-bench-prefect-{suffix}",
            None,
            full_name="D5 Benchmark Prefect",
            role=Role.PREFECT,
        )
        reporter = UserAccount.objects.create_user(
            f"d5-bench-reporter-{suffix}",
            None,
            full_name="D5 Benchmark Reporter",
            role=Role.REPORTER,
        )
        officer = UserAccount.objects.create_user(
            f"d5-bench-clearance-{suffix}",
            None,
            full_name="D5 Benchmark Clearance Officer",
            role=Role.CLEARANCE,
        )
        student = Student.objects.create(
            student_number=f"HSU-D5-{suffix[:6]}",
            full_name="D5 Benchmark Student",
            program="BS Benchmark",
            year_level=2,
        )

        entry = get_rulebook().offense_for_section("§3.3.2")
        offense, _ = Offense.objects.get_or_create(
            handbook_section=entry.section,
            defaults={
                "offense_name": entry.name,
                "category": entry.category,
                "severity": entry.severity,
            },
        )
        incident = IncidentReport.objects.create(
            reported_by=reporter,
            student=student,
            offense=offense,
            incident_datetime=timezone.now() - timedelta(hours=2),
            location="Benchmark hall",
            description="D5 H-03 benchmark narrative; this row is rolled back.",
        )

        substantiated = substantiate_incident(prefect, incident)
        baseline = substantiated.recommendation.baseline_sanction
        if baseline is None:
            raise CommandError("The rulebook supplied no baseline for the benchmark profile.")
        finalize_sanction(
            prefect,
            substantiated.sanction,
            final_sanction=baseline,
            service_activity="Benchmark community service",
        )
        if baseline not in (SanctionClass.COMMUNITY_SERVICE, SanctionClass.SUSPENSION, SanctionClass.DISMISSAL):
            raise CommandError("The benchmark profile did not produce a clearance-holding sanction.")
        student.refresh_from_db()
        if student.standing_status != "PENDING_SANCTION":
            raise CommandError("The benchmark profile did not refresh the student's standing.")

        evaluation_client = Client()
        evaluation_client.force_login(prefect)
        clearance_client = Client()
        clearance_client.force_login(officer)

        evaluate_url = reverse("api_sanction_evaluate")
        clearance_url = reverse("api_clearance_standing", args=[student.student_number])

        evaluation = self._measure(
            lambda: evaluation_client.post(
                evaluate_url,
                data='{"incident_id": %d}' % incident.pk,
                content_type="application/json",
            ),
            iterations=iterations,
            warmup=warmup,
            label="sanction evaluation",
        )
        clearance = self._measure(
            lambda: clearance_client.get(clearance_url),
            iterations=iterations,
            warmup=warmup,
            label="clearance query",
        )
        propagation = self._measure_signal(
            incident, iterations=iterations, warmup=warmup
        )

        return {
            "target_ms": target_ms,
            "sanction_evaluation_ms": evaluation,
            "clearance_ms": clearance,
            "incident_reported_propagation_ms": propagation,
            "sanction_evaluation_pass": evaluation["average"] <= target_ms,
            "clearance_pass": clearance["average"] <= target_ms,
        }

    def _measure(self, call, *, iterations: int, warmup: int, label: str) -> dict:
        for _ in range(warmup):
            response = call()
            if response.status_code != 200:
                raise CommandError(
                    f"{label} warm-up returned HTTP {response.status_code}; benchmark data is invalid."
                )
        samples: list[float] = []
        for _ in range(iterations):
            started = time.perf_counter_ns()
            response = call()
            elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
            if response.status_code != 200:
                raise CommandError(
                    f"{label} returned HTTP {response.status_code}; benchmark data is invalid."
                )
            samples.append(elapsed_ms)
        return self._summary(samples)

    def _measure_signal(self, incident, *, iterations: int, warmup: int) -> dict:
        def receiver(sender, incident, **kwargs):
            return None

        incident_reported.connect(receiver, weak=False)
        try:
            for _ in range(warmup):
                _announce(incident)
            samples: list[float] = []
            for _ in range(iterations):
                started = time.perf_counter_ns()
                _announce(incident)
                samples.append((time.perf_counter_ns() - started) / 1_000_000)
        finally:
            incident_reported.disconnect(receiver)
        return self._summary(samples)

    @staticmethod
    def _summary(samples: list[float]) -> dict:
        ordered = sorted(samples)
        index = min(len(ordered) - 1, int(0.95 * (len(ordered) - 1)))
        return {
            "iterations": len(samples),
            "average": statistics.mean(samples),
            "minimum": ordered[0],
            "median": statistics.median(ordered),
            "p95": ordered[index],
            "maximum": ordered[-1],
        }

    def _format_report(self, results: dict, *, iterations: int, warmup: int, target_ms: float) -> str:
        def line(label: str, summary: dict, passed: bool | None = None) -> str:
            verdict = "" if passed is None else (" PASS" if passed else " FAIL")
            return (
                f"{label}: average {summary['average']:.3f} ms, median {summary['median']:.3f} ms, "
                f"p95 {summary['p95']:.3f} ms, min {summary['minimum']:.3f} ms, "
                f"max {summary['maximum']:.3f} ms ({summary['iterations']} runs){verdict}"
            )

        return "\n".join(
            [
                "D5 H-03 measurement (in-process Django test client over the Compose SQL Server database)",
                "Not a production/network benchmark: no nginx, Gunicorn, TLS or socket is in the path.",
                f"Warm-up runs: {warmup}; measured runs: {iterations}; target: <= {target_ms:.1f} ms average",
                line(
                    "Sanction evaluation POST /api/sanctions/evaluate",
                    results["sanction_evaluation_ms"],
                    results["sanction_evaluation_pass"],
                ),
                line(
                    "Clearance query GET /api/clearance/{student_id}",
                    results["clearance_ms"],
                    results["clearance_pass"],
                ),
                line(
                    "incident_reported after-commit callback -> in-process test receiver",
                    results["incident_reported_propagation_ms"],
                ),
                "The signal figure excludes commit scheduling and uses no broker; it is not a network latency.",
            ]
        )
