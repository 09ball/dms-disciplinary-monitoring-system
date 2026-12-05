import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

MIB = 1024 * 1024


class RequestLimitConsistencyTests(SimpleTestCase):

    def test_nginx_and_django_cap_a_request_at_the_same_size(self):
        template = (Path(settings.BASE_DIR) / "docker" / "nginx" / "default.conf.template").read_text()
        (megabytes,) = re.findall(r"client_max_body_size\s+(\d+)m;", template)
        self.assertEqual(int(megabytes) * MIB, settings.MAX_REQUEST_BODY_BYTES)

    def test_a_full_set_of_evidence_fits_inside_the_request_cap_with_room_for_the_form(self):
        self.assertLess(settings.EVIDENCE_MAX_TOTAL_BYTES, settings.MAX_REQUEST_BODY_BYTES)

    def test_five_files_of_the_per_file_limit_exactly_reach_the_combined_limit(self):
        self.assertEqual(settings.EVIDENCE_MAX_FILES * settings.EVIDENCE_MAX_FILE_BYTES, settings.EVIDENCE_MAX_TOTAL_BYTES)
