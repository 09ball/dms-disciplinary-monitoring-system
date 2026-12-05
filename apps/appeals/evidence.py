import os
import re
import uuid
from pathlib import Path
from typing import BinaryIO

from django.conf import settings

from incidents.evidence import EvidenceRejected, ValidatedEvidence, validate_evidence

APPEAL_DOCUMENT_SUBDIR = "appeals"

_STORED_PATH = re.compile(
    r"appeals/(\d+)/([0-9a-f]{32})(\.jpg|\.png|\.pdf)"
)


class AppealDocumentNotFound(Exception):
    pass


def validate_appeal_document(document) -> ValidatedEvidence | None:
    if document is None:
        return None
    accepted = validate_evidence([document])
    if len(accepted) != 1:
        raise EvidenceRejected(["Attach at most one proof document."])
    return accepted[0]


class AppealDocumentStore:

    def __init__(self, root):
        self.root = Path(root)

    def save(self, appeal_id: int, item: ValidatedEvidence) -> str:
        directory = self.root / APPEAL_DOCUMENT_SUBDIR / str(int(appeal_id))
        directory.mkdir(parents=True, exist_ok=True, mode=0o750)
        name = f"{uuid.uuid4().hex}{item.extension}"
        relative_path = f"{APPEAL_DOCUMENT_SUBDIR}/{int(appeal_id)}/{name}"
        descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        try:
            with os.fdopen(descriptor, "wb") as out:
                for chunk in item.file.chunks():
                    out.write(chunk)
        except BaseException:
            self.delete([relative_path])
            raise
        return relative_path

    def open(self, relative_path: str) -> BinaryIO:
        if not _STORED_PATH.fullmatch(relative_path or ""):
            raise AppealDocumentNotFound(relative_path)
        candidate = self.root / relative_path
        try:
            if candidate.is_symlink():
                raise AppealDocumentNotFound(relative_path)
            resolved = candidate.resolve(strict=True)
            if self.root.resolve() not in resolved.parents or not resolved.is_file():
                raise AppealDocumentNotFound(relative_path)
            return open(resolved, "rb")
        except OSError as error:
            raise AppealDocumentNotFound(relative_path) from error

    def delete(self, relative_paths) -> None:
        for relative_path in relative_paths:
            if not _STORED_PATH.fullmatch(relative_path or ""):
                continue
            path = self.root / relative_path
            try:
                path.unlink(missing_ok=True)
                path.parent.rmdir()
            except OSError:
                pass


def get_appeal_document_store() -> AppealDocumentStore:
    return AppealDocumentStore(settings.EVIDENCE_ROOT)
