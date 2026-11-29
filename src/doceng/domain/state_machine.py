from doceng.domain.enums import DocumentStatus, RequestStatus
from doceng.domain.errors import DomainValidationError

REQUEST_TRANSITIONS: dict[RequestStatus, frozenset[RequestStatus]] = {
    RequestStatus.RECEIVED: frozenset({RequestStatus.QUEUED, RequestStatus.FAILED}),
    RequestStatus.QUEUED: frozenset({RequestStatus.PROCESSING, RequestStatus.FAILED}),
    RequestStatus.PROCESSING: frozenset(
        {RequestStatus.QUEUED, RequestStatus.COMPLETED, RequestStatus.FAILED}
    ),
    RequestStatus.COMPLETED: frozenset(),
    RequestStatus.FAILED: frozenset(),
}


DOCUMENT_TRANSITIONS: dict[DocumentStatus, frozenset[DocumentStatus]] = {
    DocumentStatus.PENDING: frozenset(
        {DocumentStatus.VERIFYING, DocumentStatus.FAILED}
    ),
    DocumentStatus.VERIFYING: frozenset(
        {
            DocumentStatus.CLASSIFYING,
            DocumentStatus.FAILED,
            DocumentStatus.NEEDS_REVIEW,
        }
    ),
    DocumentStatus.CLASSIFYING: frozenset(
        {
            DocumentStatus.EXTRACTING,
            DocumentStatus.COMPLETED,
            DocumentStatus.FAILED,
            DocumentStatus.NEEDS_REVIEW,
        }
    ),
    DocumentStatus.EXTRACTING: frozenset(
        {
            DocumentStatus.COMPLETED,
            DocumentStatus.FAILED,
            DocumentStatus.NEEDS_REVIEW,
        }
    ),
    DocumentStatus.COMPLETED: frozenset(),
    DocumentStatus.FAILED: frozenset(),
    DocumentStatus.NEEDS_REVIEW: frozenset(),
}


def transition_request(
    current: RequestStatus,
    target: RequestStatus,
) -> RequestStatus:
    if target not in REQUEST_TRANSITIONS[current]:
        raise DomainValidationError(
            f"invalid request state transition: {current.value} -> {target.value}"
        )
    return target


def transition_document(
    current: DocumentStatus,
    target: DocumentStatus,
) -> DocumentStatus:
    if target not in DOCUMENT_TRANSITIONS[current]:
        raise DomainValidationError(
            f"invalid document state transition: {current.value} -> {target.value}"
        )
    return target
