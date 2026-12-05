from dataclasses import dataclass

from incidents.evidence import EvidenceRejected

from .evidence import validate_appeal_document
from .models import Appeal
from .services import AppealDocumentError, AppealError, file_appeal


@dataclass
class AppealIntakeResult:
    appeal: Appeal | None
    errors: dict[str, list[str]]


def submit_appeal(student_user, sanction, *, reason, documents=()) -> AppealIntakeResult:
    text = (reason or "").strip()
    documents = list(documents)
    errors: dict[str, list[str]] = {}

    if not text:
        errors["reason"] = ["An appeal needs a written reason."]
    if len(documents) > 1:
        errors["document"] = ["Attach at most one proof document."]

    document = documents[0] if len(documents) == 1 else None
    accepted = None
    if document is not None:
        try:
            accepted = validate_appeal_document(document)
        except EvidenceRejected as error:
            errors["document"] = error.problems

    if errors:
        return AppealIntakeResult(None, errors)

    try:
        appeal = file_appeal(student_user, sanction, reason=text, document=accepted)
    except AppealDocumentError as error:
        return AppealIntakeResult(None, {"document": error.problems})
    except AppealError as error:
        return AppealIntakeResult(None, {"reason": [str(error)]})
    return AppealIntakeResult(appeal, {})


def submit_posted_appeal(request, sanction) -> AppealIntakeResult:
    return submit_appeal(
        request.user,
        sanction,
        reason=request.POST.get("reason"),
        documents=request.FILES.getlist("document"),
    )
