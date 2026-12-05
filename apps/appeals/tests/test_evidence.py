import os
import stat
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from appeals.evidence import AppealDocumentNotFound, AppealDocumentStore, validate_appeal_document
from incidents.evidence import EvidenceRejected

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.4\n" + b"\x00" * 32 + b"\n%%EOF\n"


def upload(name="proof.jpg", content=JPEG, content_type="image/jpeg"):
    return SimpleUploadedFile(name, content, content_type=content_type)


def problems_of(document) -> str:
    with SimpleTestCase().assertRaises(EvidenceRejected) as caught:
        validate_appeal_document(document)
    return " | ".join(caught.exception.problems)


class ValidateAppealDocumentTests(SimpleTestCase):
    def test_no_document_is_allowed(self):
        self.assertIsNone(validate_appeal_document(None))

    def test_a_genuine_jpeg_png_or_pdf_is_accepted(self):
        for uploaded, extension in (
            (upload("a.jpg", JPEG, "image/jpeg"), ".jpg"),
            (upload("b.png", PNG, "image/png"), ".png"),
            (upload("c.pdf", PDF, "application/pdf"), ".pdf"),
        ):
            with self.subTest(name=uploaded.name):
                accepted = validate_appeal_document(uploaded)
                self.assertEqual(accepted.extension, extension)

    def test_a_forged_or_unknown_file_type_is_rejected(self):
        self.assertIn(
            "JPEG, PNG or PDF",
            problems_of(upload("proof.exe", JPEG, "image/jpeg")),
        )
        self.assertIn(
            "content does not match",
            problems_of(upload("proof.jpg", b"<html>not an image</html>", "image/jpeg")),
        )

    def test_an_empty_file_is_rejected(self):
        self.assertIn("is empty", problems_of(upload("empty.jpg", b"")))

    @override_settings(EVIDENCE_MAX_FILE_BYTES=100)
    def test_the_file_size_limit_is_enforced(self):
        self.assertIn(
            "larger than",
            problems_of(upload("big.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 200)),
        )


class AppealDocumentStoreTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        self.store = AppealDocumentStore(self.root)

    def saved(self, *, appeal_id=5, uploaded=None):
        return self.store.save(
            appeal_id, validate_appeal_document(uploaded or upload())
        )

    def test_documents_are_stored_under_the_appeal_with_server_chosen_names(self):
        path = self.saved(uploaded=upload("../../secret.pdf", PDF, "application/pdf"))

        self.assertRegex(path, r"^appeals/5/[0-9a-f]{32}\.pdf$")
        self.assertNotIn("secret", path)
        self.assertEqual((self.root / path).read_bytes(), PDF)

    def test_stored_documents_are_not_world_readable_or_writable(self):
        path = self.saved()
        mode = stat.S_IMODE(os.stat(self.root / path).st_mode)
        self.assertEqual(mode & 0o007, 0)

    def test_a_stored_document_can_be_opened_again_and_unsafe_paths_are_refused(self):
        path = self.saved()
        with self.store.open(path) as handle:
            self.assertEqual(handle.read(), JPEG)
        for bad in (
            "../../etc/passwd",
            "appeals/5/../../../etc/passwd",
            "appeals/5/notahexname.jpg",
            "appeals/x/" + "a" * 32 + ".jpg",
            "appeals/5/" + "a" * 32 + ".exe",
            "",
        ):
            with self.subTest(path=bad), self.assertRaises(AppealDocumentNotFound):
                self.store.open(bad)

    def test_a_symlink_planted_in_the_store_is_not_followed(self):
        directory = self.root / "appeals" / "5"
        directory.mkdir(parents=True)
        target = Path(self.root).parent / "secret.txt"
        target.write_text("secret")
        link = directory / ("b" * 32 + ".jpg")
        link.symlink_to(target)
        with self.assertRaises(AppealDocumentNotFound):
            self.store.open(f"appeals/5/{'b' * 32}.jpg")

    def test_a_failure_part_way_through_leaves_no_file_behind(self):
        class FailsWhileWriting:
            def chunks(self):
                raise OSError("disk full")

        accepted = validate_appeal_document(upload())
        broken = accepted.__class__(
            extension=".jpg",
            content_type="image/jpeg",
            file=FailsWhileWriting(),
            size=10,
        )
        with self.assertRaises(OSError):
            self.store.save(5, broken)
        self.assertEqual(
            [p for p in (self.root / "appeals").rglob("*") if p.is_file()], []
        )

    def test_delete_removes_the_document_and_ignores_unsafe_paths(self):
        path = self.saved()
        self.store.delete([path, "../../etc/passwd", "nonsense"])
        self.assertFalse((self.root / path).exists())
