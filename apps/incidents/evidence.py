import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Sequence

from django.conf import settings

MIB = 1024 * 1024


@dataclass(frozen=True)
class _Kind:
    content_type: str
    extension: str
    magic: bytes
    accepted_extensions: frozenset[str]
    label: str


KINDS = (
    _Kind("image/jpeg", ".jpg", b"\xff\xd8\xff", frozenset({".jpg", ".jpeg"}), "JPEG image"),
    _Kind("image/png", ".png", b"\x89PNG\r\n\x1a\n", frozenset({".png"}), "PNG image"),
    _Kind("application/pdf", ".pdf", b"%PDF-", frozenset({".pdf"}), "PDF document"),
)
ALLOWED_CONTENT_TYPES = tuple(kind.content_type for kind in KINDS)
ALLOWED_EXTENSIONS = tuple(sorted(ext for kind in KINDS for ext in kind.accepted_extensions))
_STORED_KINDS = {kind.extension: kind for kind in KINDS}

_HEAD_BYTES = 16
_STORED_PATH = re.compile(r"incidents/(\d+)/([0-9a-f]{32})(" + "|".join(re.escape(kind.extension) for kind in KINDS) + ")")


class EvidenceRejected(Exception):

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


class EvidenceNotFound(Exception):
    pass


@dataclass(frozen=True)
class ValidatedEvidence:
    extension: str
    content_type: str
    file: object
    size: int


def _megabytes(limit: int) -> str:
    value = round(limit / MIB, 1)
    return f"{int(value) if value == int(value) else value} MB"


def _kind_by_extension(extension: str) -> _Kind | None:
    return next((k for k in KINDS if extension in k.accepted_extensions), None)


def _kind_by_content_type(content_type: str) -> _Kind | None:
    return next((k for k in KINDS if k.content_type == content_type), None)


def _kind_by_magic(head: bytes) -> _Kind | None:
    return next((k for k in KINDS if head.startswith(k.magic)), None)


def validate_evidence(files: Sequence) -> list[ValidatedEvidence]:
    problems: list[str] = []
    accepted: list[ValidatedEvidence] = []
    max_files = settings.EVIDENCE_MAX_FILES
    max_file = settings.EVIDENCE_MAX_FILE_BYTES

    if len(files) > max_files:
        problems.append(f"Attach at most {max_files} files.")

    total = 0
    for upload in files:
        name = upload.name
        total += upload.size
        if upload.size == 0:
            problems.append(f'"{name}" is empty.')
            continue
        if upload.size > max_file:
            problems.append(f'"{name}" is larger than {_megabytes(max_file)}.')
            continue

        extension = Path(name).suffix.lower()
        by_extension = _kind_by_extension(extension)
        by_declared_type = _kind_by_content_type(upload.content_type or "")
        if by_extension is None or by_declared_type is None:
            problems.append(f'"{name}" must be a JPEG, PNG or PDF file.')
            continue

        upload.seek(0)
        head = upload.read(_HEAD_BYTES)
        upload.seek(0)
        by_content = _kind_by_magic(head)
        if by_content is None or not (by_extension == by_declared_type == by_content):
            problems.append(f'"{name}" content does not match its file type.')
            continue

        accepted.append(
            ValidatedEvidence(by_content.extension, by_content.content_type, upload, upload.size)
        )

    if total > settings.EVIDENCE_MAX_TOTAL_BYTES:
        problems.append(f"The files together are larger than {_megabytes(settings.EVIDENCE_MAX_TOTAL_BYTES)}.")
    if problems:
        raise EvidenceRejected(problems)
    return accepted


class EvidenceStore:

    def __init__(self, root):
        self.root = Path(root)

    def save(self, incident_id: int, items: Sequence[ValidatedEvidence]) -> list[str]:
        directory = self.root / "incidents" / str(int(incident_id))
        directory.mkdir(parents=True, exist_ok=True, mode=0o750)
        written: list[str] = []
        try:
            for item in items:
                name = f"{uuid.uuid4().hex}{item.extension}"
                descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
                written.append(f"incidents/{int(incident_id)}/{name}")
                with os.fdopen(descriptor, "wb") as out:
                    for chunk in item.file.chunks():
                        out.write(chunk)
        except BaseException:
            self.delete(written)
            raise
        return written

    def open(self, relative_path: str) -> BinaryIO:
        if not _STORED_PATH.fullmatch(relative_path or ""):
            raise EvidenceNotFound(relative_path)
        candidate = self.root / relative_path
        try:
            if candidate.is_symlink():
                raise EvidenceNotFound(relative_path)
            resolved = candidate.resolve(strict=True)
            if self.root.resolve() not in resolved.parents or not resolved.is_file():
                raise EvidenceNotFound(relative_path)
            return open(resolved, "rb")
        except OSError as error:
            raise EvidenceNotFound(relative_path) from error

    def delete(self, relative_paths: Sequence[str]) -> None:
        for relative_path in relative_paths:
            if not _STORED_PATH.fullmatch(relative_path or ""):
                continue
            path = self.root / relative_path
            try:
                path.unlink(missing_ok=True)
                path.parent.rmdir()
            except OSError:
                pass


def content_type_of_stored(relative_path: str) -> str:
    return _STORED_KINDS[Path(relative_path).suffix].content_type


def label_of_stored(relative_path: str) -> str:
    return _STORED_KINDS[Path(relative_path).suffix].label


def get_evidence_store() -> EvidenceStore:
    return EvidenceStore(settings.EVIDENCE_ROOT)
