from uuid import UUID

import pytest

from doceng.domain.enums import (
    DocumentStatus,
    DocumentType,
    RequestStatus,
    StorageType,
)
from doceng.domain.errors import (
    BusinessValidationFailure,
    DomainValidationError,
    TechnicalFailure,
    ValidationIssue,
)
from doceng.domain.models import (
    ClassificationOutcome,
    DocumentReference,
    ProcessingRequest,
    StorageReference,
)
from doceng.domain.state_machine import (
    transition_document,
    transition_request,
)


def test_valid_processing_request() -> None:
    document = DocumentReference(
        document_id="invoice-001",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="invoices/invoice-001.pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )

    request = ProcessingRequest(
        trace_id=UUID("7d3dfcc0-ec61-4bda-a31b-77b711cd8122"),
        requestor_id="local-demo",
        documents=(document,),
    )

    assert request.documents == (document,)


def test_processing_request_rejects_duplicate_document_ids() -> None:
    storage = StorageReference(
        storage_type=StorageType.LOCAL_FILESYSTEM,
        path="invoice.pdf",
    )
    document = DocumentReference(
        document_id="same-id",
        storage=storage,
        declared_type=DocumentType.INVOICE,
    )

    with pytest.raises(DomainValidationError):
        ProcessingRequest(
            trace_id=UUID("7d3dfcc0-ec61-4bda-a31b-77b711cd8122"),
            requestor_id="local-demo",
            documents=(document, document),
        )


def test_request_and_document_state_transitions_are_validated() -> None:
    assert transition_request(RequestStatus.RECEIVED, RequestStatus.QUEUED) == (
        RequestStatus.QUEUED
    )
    assert (
        transition_document(
            DocumentStatus.VERIFYING,
            DocumentStatus.CLASSIFYING,
        )
        == DocumentStatus.CLASSIFYING
    )

    with pytest.raises(DomainValidationError):
        transition_request(RequestStatus.COMPLETED, RequestStatus.PROCESSING)

    with pytest.raises(DomainValidationError):
        transition_document(DocumentStatus.PENDING, DocumentStatus.COMPLETED)


def test_business_validation_and_technical_failures_remain_distinct() -> None:
    issue = ValidationIssue(code="missing_gst", message="GST is missing")
    business = BusinessValidationFailure(
        code="validation_failed",
        message="Extracted data is incomplete",
        issues=(issue,),
    )
    technical = TechnicalFailure(
        code="parser_failed",
        message="The document could not be parsed",
    )

    assert business.retryable is False
    assert technical.retryable is True


def test_classification_confidence_is_validated() -> None:
    with pytest.raises(DomainValidationError):
        ClassificationOutcome(
            document_type_ai=DocumentType.INVOICE,
            confidence=1.1,
        )
