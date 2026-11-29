from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from doceng.domain.enums import DocumentStatus, DocumentType, RequestStatus, StorageType


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StorageInfo(ContractModel):
    storage_type: StorageType
    path: str = Field(min_length=1)
    file_name: str | None = None
    content_type: str | None = None


class DocumentInput(ContractModel):
    document_id: str = Field(min_length=1, max_length=128)
    storage_info: StorageInfo
    document_type: DocumentType


class SubmissionEnvelope(ContractModel):
    documents: list[DocumentInput] = Field(min_length=1)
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
