import os
import re
import stat
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from incidents.evidence import EvidenceNotFound, EvidenceRejected, EvidenceStore, validate_evidence

MIB = 1024 * 1024
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"


def upload(name="a.jpg", content=JPEG, content_type="image/jpeg"):
    return SimpleUploadedFile(name, content, content_type=content_type)


def padded(header: bytes, size: int) -> bytes:
    return header + b"\x00" * (size - len(header))


def problems_of(files) -> str:
    with SimpleTestCase().assertRaises(EvidenceRejected) as caught:
        validate_evidence(files)
    return " | ".join(caught.exception.problems)


class ValidateEvidenceTests(SimpleTestCase):
    def test_a_genuine_jpeg_png_and_pdf_are_accepted(self):
        accepted = validate_evidence([
            upload("photo.jpg", JPEG, "image/jpeg"),
            upload("shot.png", PNG, "image/png"),
            upload("report.pdf", PDF, "application/pdf"),
        ])
        self.assertEqual([(e.extension, e.content_type) for e in accepted], [
            (".jpg", "image/jpeg"), (".png", "image/png"), (".pdf", "application/pdf"),
        ])

    def test_no_files_is_fine_because_evidence_is_optional(self):
        self.assertEqual(validate_evidence([]), [])

    def test_extension_case_and_the_jpeg_spelling_do_not_matter(self):
        accepted = validate_evidence([upload("A.JPG"), upload("b.jpeg")])
        self.assertEqual([e.extension for e in accepted], [".jpg", ".jpg"])

    def test_at_most_five_files(self):
        self.assertEqual(len(validate_evidence([upload(f"f{i}.jpg") for i in range(5)])), 5)
        self.assertIn("at most 5 files", problems_of([upload(f"f{i}.jpg") for i in range(6)]))

    def test_a_file_may_be_exactly_5_mb_but_not_a_byte_more(self):
        self.assertEqual(len(validate_evidence([upload("ok.jpg", padded(JPEG, 5 * MIB))])), 1)
        self.assertIn('"big.jpg" is larger than 5 MB', problems_of([upload("big.jpg", padded(JPEG, 5 * MIB + 1))]))

    def test_five_files_of_5_mb_reach_the_25_mb_total_exactly(self):
        files = [upload(f"f{i}.jpg", padded(JPEG, 5 * MIB)) for i in range(5)]
        self.assertEqual(len(validate_evidence(files)), 5)

    @override_settings(EVIDENCE_MAX_TOTAL_BYTES=3000)
    def test_the_combined_size_limit_is_enforced_on_its_own(self):
        files = [upload("a.jpg", padded(JPEG, 2000)), upload("b.jpg", padded(JPEG, 2000))]
        self.assertIn("together are larger than", problems_of(files))

    def test_an_empty_file_is_rejected(self):
        self.assertIn('"empty.jpg" is empty', problems_of([upload("empty.jpg", b"")]))

    def test_other_file_types_are_rejected_even_with_a_forged_content_type(self):
        for name in ("run.exe", "page.html", "image.svg", "anim.gif", "doc.docx", "noextension"):
            with self.subTest(name=name):
                self.assertIn("JPEG, PNG or PDF", problems_of([upload(name, JPEG, "image/jpeg")]))

    def test_a_disallowed_declared_content_type_is_rejected(self):
        self.assertIn("JPEG, PNG or PDF", problems_of([upload("a.jpg", JPEG, "text/html")]))
        self.assertIn("JPEG, PNG or PDF", problems_of([upload("a.jpg", JPEG, "application/octet-stream")]))

    def test_content_that_is_not_what_it_claims_to_be_is_rejected_by_its_magic_bytes(self):
        fakes = {
            "html": b"<html><script>alert(1)</script></html>",
            "text": b"just some text pretending to be a picture",
            "windows program": b"MZ\x90\x00" + b"\x00" * 30,
        }
        for label, content in fakes.items():
            with self.subTest(label):
                self.assertIn("content does not match", problems_of([upload("evidence.jpg", content, "image/jpeg")]))

    def test_extension_declared_type_and_real_content_must_all_agree(self):
        self.assertIn("content does not match", problems_of([upload("a.jpg", PNG, "image/jpeg")]))
        self.assertIn("content does not match", problems_of([upload("a.png", PDF, "image/png")]))
        self.assertIn("content does not match", problems_of([upload("a.pdf", PDF, "image/jpeg")]))

    def test_every_problem_is_reported_not_only_the_first(self):
        text = problems_of([upload("bad1.exe", b"MZ"), upload("bad2.jpg", b"", "image/jpeg")])
        self.assertIn("bad1.exe", text)
        self.assertIn("bad2.jpg", text)


class EvidenceStoreTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "evidence"
        self.store = EvidenceStore(self.root)

    def saved(self, *uploads, incident_id=12):
        return self.store.save(incident_id, validate_evidence(list(uploads)))

    def test_files_are_stored_under_the_incident_with_server_chosen_names(self):
        (path,) = self.saved(upload("../../etc/passwd.jpg", JPEG))

        self.assertRegex(path, r"^incidents/12/[0-9a-f]{32}\.jpg$")
        self.assertNotIn("passwd", path)
        self.assertEqual((self.root / path).read_bytes(), JPEG)

    def test_nothing_is_ever_written_outside_the_evidence_root(self):
        self.saved(upload("../../escape.jpg", JPEG))
        outside = [p for p in Path(self.tmp.name).rglob("*") if self.root not in p.parents and p != self.root and p != Path(self.tmp.name)]
        self.assertEqual(outside, [])

    def test_stored_files_are_not_world_readable_or_writable(self):
        (path,) = self.saved(upload())
        mode = stat.S_IMODE(os.stat(self.root / path).st_mode)
        self.assertEqual(mode & 0o007, 0)

    def test_a_stored_file_can_be_opened_again_by_its_path(self):
        (path,) = self.saved(upload("r.pdf", PDF, "application/pdf"))
        with self.store.open(path) as handle:
            self.assertEqual(handle.read(), PDF)

    def test_paths_that_could_escape_the_store_are_refused(self):
        self.saved(upload())
        for bad in (
            "../../etc/passwd", "incidents/12/../../../etc/passwd", "/etc/passwd",
            "incidents/12/notahexname.jpg", "incidents/x/" + "a" * 32 + ".jpg", "incidents/12/" + "a" * 32 + ".exe", "",
        ):
            with self.subTest(path=bad), self.assertRaises(EvidenceNotFound):
                self.store.open(bad)

    def test_a_symlink_planted_in_the_store_is_not_followed(self):
        directory = self.root / "incidents" / "12"
        directory.mkdir(parents=True)
        target = Path(self.tmp.name) / "secret.txt"
        target.write_text("secret")
        link = directory / ("b" * 32 + ".jpg")
        link.symlink_to(target)
        with self.assertRaises(EvidenceNotFound):
            self.store.open(f"incidents/12/{'b' * 32}.jpg")

    def test_a_missing_file_is_reported_as_not_found(self):
        with self.assertRaises(EvidenceNotFound):
            self.store.open(f"incidents/12/{'c' * 32}.png")

    def test_a_failure_part_way_through_leaves_no_files_behind(self):
        class FailsWhileWriting:
            name = "boom.jpg"
            size = 10

            def chunks(self):
                raise OSError("disk full")

        good = validate_evidence([upload("first.jpg")])[0]
        broken = good.__class__(extension=".jpg", content_type="image/jpeg", file=FailsWhileWriting(), size=10)

        with self.assertRaises(OSError):
            self.store.save(12, [good, broken])

        self.assertEqual([p for p in (self.root / "incidents").rglob("*") if p.is_file()], [])

    def test_delete_removes_files_and_ignores_unsafe_paths(self):
        (path,) = self.saved(upload())
        self.store.delete([path, "../../etc/passwd", "nonsense"])
        self.assertFalse((self.root / path).exists())
