from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any
from uuid import UUID

from doceng.domain.enums import (
    ClassificationStatus,
    DocumentStatus,
    DocumentType,
    ProcessingOutcomeKind,
    RequestStatus,
    StorageType,
)
from doceng.domain.errors import (
    DomainOutcome,
    DomainValidationError,
    ValidationIssue,
)


@dataclass(frozen=True)
class StorageReference:
    storage_type: StorageType
    path: str
    file_name: str | None = None
    content_type: str | None = None

    def __post_init__(self) -> None:
        if not self.path.strip():
            raise DomainValidationError("storage reference path must not be empty")
        posix_path = PurePosixPath(self.path)
        windows_path = PureWindowsPath(self.path)
        if (
            posix_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or ".." in posix_path.parts
            or ".." in windows_path.parts
        ):
            raise DomainValidationError(
                "storage reference path must be relative and contain no traversal"
            )


@dataclass(frozen=True)
class DocumentReference:
    document_id: str
    storage: StorageReference
    declared_type: DocumentType

    def __post_init__(self) -> None:
        if not 1 <= len(self.document_id) <= 128:
            raise DomainValidationError(
                "document_id must contain between 1 and 128 characters"
            )


@dataclass(frozen=True)
class VerifiedDocument:
    reference: DocumentReference
    content: bytes
    media_type: str
    size_bytes: int


@dataclass(frozen=True)
class ProcessingRequest:
    trace_id: UUID
    requestor_id: str
    documents: tuple[DocumentReference, ...]
    additional_info: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.trace_id, UUID):
            raise DomainValidationError("trace_id must be a UUID")
        if not self.requestor_id.strip():
            raise DomainValidationError("requestor_id must not be empty")
        if len(self.requestor_id) > 128:
            raise DomainValidationError(
                "requestor_id must contain at most 128 characters"
            )
        if not self.documents:
            raise DomainValidationError(
                "a processing request needs one or more documents"
            )
        if len(self.documents) > 100:
            raise DomainValidationError(
                "a processing request supports at most 100 documents"
            )
        document_ids = [document.document_id for document in self.documents]
        if len(document_ids) != len(set(document_ids)):
            raise DomainValidationError("document_id values must be unique")


@dataclass(frozen=True)
class ClassificationOutcome:
    document_type_ai: DocumentType | None
    confidence: float
    status: ClassificationStatus = ClassificationStatus.CLASSIFIED
    findings: tuple[ValidationIssue, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise DomainValidationError(
                "classification confidence must be between 0 and 1"
            )
        if (
            self.status is ClassificationStatus.CLASSIFIED
            and self.document_type_ai is None
        ):
            raise DomainValidationError(
                "classified outcomes must include a document category"
            )
        if (
            self.status is ClassificationStatus.UNCLASSIFIED
            and self.document_type_ai is not None
        ):
            raise DomainValidationError(
                "unclassified outcomes must not include a document category"
            )

    @property
    def category(self) -> DocumentType | None:
        return self.document_type_ai


@dataclass(frozen=True)
class ExtractionField:
    name: str
    value_type: str
    required: bool = True
    format: str | None = None


@dataclass(frozen=True)
class ExtractionSchema:
    category: DocumentType
    version: str
    fields: tuple[ExtractionField, ...]

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise DomainValidationError("extraction schema version must not be empty")
        field_names = [item.name for item in self.fields]
        if len(field_names) != len(set(field_names)):
            raise DomainValidationError("extraction schema field names must be unique")


@dataclass(frozen=True)
class ExtractionRequest:
    document_reference: DocumentReference
    classification: ClassificationOutcome
    schema: ExtractionSchema
    selected_fields: tuple[str, ...]
    verified_document: VerifiedDocument

    def __post_init__(self) -> None:
        if self.classification.status is not ClassificationStatus.CLASSIFIED:
            raise DomainValidationError(
                "extraction requires a successful classification"
            )
        if self.classification.category is None:
            raise DomainValidationError(
                "extraction requires a classified document category"
            )
        if self.classification.category is not self.schema.category:
            raise DomainValidationError(
                "extraction schema must match the classified document category"
            )
        if self.verified_document.reference != self.document_reference:
            raise DomainValidationError(
                "extraction requires the verified document for this reference"
            )
        if not self.selected_fields:
            raise DomainValidationError(
                "extraction requires at least one selected field"
            )
        schema_fields = {item.name for item in self.schema.fields}
        if not set(self.selected_fields) <= schema_fields:
            raise DomainValidationError(
                "selected extraction fields must belong to the supplied schema"
            )


@dataclass(frozen=True)
class ExtractionResult:
    extracted_info: dict[str, Any]
    mock_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DocumentProcessingRecord:
    document_id: str
    declared_type: DocumentType
    status: DocumentStatus = DocumentStatus.PENDING
    classification: ClassificationOutcome | None = None
    extracted_info: dict[str, Any] = field(default_factory=dict)
    validation_findings: tuple[ValidationIssue, ...] = ()
    outcome_kind: ProcessingOutcomeKind = ProcessingOutcomeKind.SUCCESS
    errors: tuple[DomainOutcome, ...] = ()


@dataclass(frozen=True)
class ProcessingRecord:
    trace_id: UUID
    requestor_id: str
    request: ProcessingRequest
    status: RequestStatus = RequestStatus.RECEIVED
    documents: tuple[DocumentProcessingRecord, ...] = ()
    attempt_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    outcome_kind: ProcessingOutcomeKind = ProcessingOutcomeKind.SUCCESS
    errors: tuple[DomainOutcome, ...] = ()

    def __post_init__(self) -> None:
        if self.trace_id != self.request.trace_id:
            raise DomainValidationError("ledger trace_id must match processing request")
        if self.requestor_id != self.request.requestor_id:
            raise DomainValidationError(
                "ledger requestor_id must match processing request"
            )
        if self.attempt_count < 0:
            raise DomainValidationError("attempt_count must not be negative")

    @property
    def submission(self) -> dict[str, Any]:
        return {
            "documents": [
                {
                    "document_id": document.document_id,
                    "storage_info": {
                        "storage_type": document.storage.storage_type,
                        "path": document.storage.path,
                        "file_name": document.storage.file_name,
                        "content_type": document.storage.content_type,
                    },
                    "document_type": document.declared_type,
                }
                for document in self.request.documents
            ],
            "additional_info": self.request.additional_info,
        }


@dataclass(frozen=True)
class ProcessingResult:
    trace_id: UUID
    requestor_id: str
    documents: tuple[DocumentProcessingRecord, ...]
    additional_info: dict[str, Any]
    outcome_kind: ProcessingOutcomeKind
    errors: tuple[DomainOutcome, ...] = ()
    is_final: bool = False


class QueueEntryState(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    DEAD_LETTER = "dead-letter"


@dataclass(frozen=True)
class QueueEntry:
    trace_id: UUID
    state: QueueEntryState
    modified_at: datetime


@dataclass(frozen=True)
class AuditEvent:
    trace_id: UUID
    event_type: str
    timestamp: datetime
    outcome: str
    document_id: str | None = None
    stage: str | None = None
    attempt: int = 0
    llm_request: dict[str, Any] | None = None
    llm_response: dict[str, Any] | None = None
    model_name: str | None = None
    model_parameters: dict[str, Any] = field(default_factory=dict)
    token_info: dict[str, int | bool] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.event_type.strip():
            raise DomainValidationError("audit event_type must not be empty")
        if not self.outcome.strip():
            raise DomainValidationError("audit outcome must not be empty")
        if self.attempt < 0:
            raise DomainValidationError("audit attempt must not be negative")
        if self.document_id is not None and not 1 <= len(self.document_id) <= 128:
            raise DomainValidationError(
                "audit document_id must contain between 1 and 128 characters"
            )
        if any(
            isinstance(value, int) and not isinstance(value, bool) and value < 0
            for value in self.token_info.values()
        ):
            raise DomainValidationError("audit token counts must not be negative")


@dataclass(frozen=True)
class VerificationOutcome:
    document_id: str
    valid: bool
    mime_type: str | None = None
    size_bytes: int = 0
    extension: str | None = None
    error_code: str | None = None
    message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
