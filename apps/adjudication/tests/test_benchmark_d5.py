from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from accounts.models import UserAccount
from audit.models import AuditTrail
from incidents.models import IncidentReport


class D5BenchmarkCommandTests(TestCase):
    def test_the_benchmark_runs_reports_and_rolls_back_its_synthetic_data(self):
        out = StringIO()

        call_command("benchmark_d5", iterations=3, warmup=1, stdout=out)

        report = out.getvalue()
        self.assertIn("D5 H-03 measurement", report)
        self.assertIn("Not a production/network benchmark", report)
        self.assertRegex(report, r"(PASS|FAIL)")
        self.assertIn("Sanction evaluation", report)
        self.assertIn("Clearance query", report)
        self.assertIn("incident_reported after-commit callback", report)
        self.assertIn("(3 runs)", report)

        self.assertEqual(IncidentReport.objects.count(), 0)
        self.assertEqual(AuditTrail.objects.count(), 0)
        self.assertFalse(UserAccount.objects.filter(username__startswith="d5-bench-").exists())
