from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from doceng.domain.enums import DocumentStatus, DocumentType, RequestStatus, StorageType


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StorageInfo(ContractModel):
    storage_type: StorageType
    path: str = Field(min_length=1)
    file_name: str | None = None
    content_type: str | None = None

    @field_validator("path")
    @classmethod
    def path_must_be_relative(cls, value: str) -> str:
        posix_path = PurePosixPath(value)
        windows_path = PureWindowsPath(value)
        if (
            posix_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or ".." in posix_path.parts
            or ".." in windows_path.parts
        ):
            raise ValueError("path must be a relative path without traversal")
        return value

    @field_validator("storage_type")
    @classmethod
    def storage_type_must_be_implemented(cls, value: StorageType) -> StorageType:
        if value is not StorageType.LOCAL_FILESYSTEM:
            raise ValueError("only local_filesystem storage is currently supported")
        return value


class DocumentInput(ContractModel):
    document_id: str = Field(min_length=1, max_length=128)
    storage_info: StorageInfo
    document_type: DocumentType


class SubmissionEnvelope(ContractModel):
    documents: list[DocumentInput] = Field(min_length=1, max_length=100)
    additional_info: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def document_ids_are_unique(self) -> "SubmissionEnvelope":
        document_ids = [document.document_id for document in self.documents]
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("document_id values must be unique within the request")
        return self


class ApiError(ContractModel):
    code: str
    category: str
    message: str
    retryable: bool


class ValidationIssue(ContractModel):
    location: list[str | int]
    message: str
    type: str


class ErrorResponse(ContractModel):
    trace_id: UUID | None = None
    error: ApiError
    issues: list[ValidationIssue] | None = None


class AcceptedResponse(ContractModel):
    trace_id: UUID
    status: RequestStatus
    status_url: str
    result_url: str


class DocumentStatusResponse(ContractModel):
    document_id: str
    status: DocumentStatus
    errors: list[ApiError] = Field(default_factory=list)


class RequestStatusResponse(ContractModel):
    trace_id: UUID
    status: RequestStatus
    documents: list[DocumentStatusResponse]
    errors: list[ApiError] = Field(default_factory=list)


class DocumentResult(DocumentInput):
    extracted_info: dict[str, Any] = Field(default_factory=dict)
    errors: list[ApiError] = Field(default_factory=list)


class RequestResultResponse(ContractModel):
    trace_id: UUID
    requestor_id: str
    documents: list[DocumentResult]
    additional_info: dict[str, Any] = Field(default_factory=dict)
    errors: list[ApiError] = Field(default_factory=list)


class HealthResponse(ContractModel):
    status: Literal["ok"]
    service: Literal["doceng"]


class ReadinessResponse(ContractModel):
    status: Literal["ready", "not_ready"]
    worker_status: Literal["running", "stale", "missing"]
    queue_available: bool
    persistence_available: bool
    input_available: bool


class QueueDiagnostics(ContractModel):
    capacity: int
    pending: int
    processing: int
    completed: int
    dead_letter: int
    remaining_capacity: int


class RuntimeConfiguration(ContractModel):
    max_document_size_bytes: int
    max_request_size_bytes: int
    max_documents: int
    max_queue_capacity: int
    max_processing_attempts: int
    processing_stale_threshold_seconds: float
    worker_poll_interval_seconds: float
    rate_limit_requests: int
    rate_limit_window_seconds: int
    log_level: str


class OperationalDiagnostics(ContractModel):
    worker_status: Literal["running", "stale", "missing"]
    worker_heartbeat_age_seconds: float | None
    queue: QueueDiagnostics
    pending_requests: int
    processing_failures: int
    recovery_events: int
    rate_limit: dict[str, int]
    runtime: RuntimeConfiguration
