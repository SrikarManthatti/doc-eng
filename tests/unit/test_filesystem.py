import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from doceng.domain.enums import (
    DocumentStatus,
    DocumentType,
    ProcessingOutcomeKind,
    RequestStatus,
    StorageType,
    ValidationSeverity,
)
from doceng.domain.errors import BusinessValidationFailure, ValidationIssue
from doceng.domain.models import (
    AuditEvent,
    DocumentProcessingRecord,
    DocumentReference,
    ProcessingRecord,
    ProcessingRequest,
    ProcessingResult,
    StorageReference,
)
from doceng.infrastructure.filesystem import (
    FilesystemAuditWriter,
    FilesystemJobQueue,
    FilesystemJobRepository,
    FilesystemResultStore,
)


def _record():
    trace_id = uuid4()
    document = DocumentReference(
        document_id="invoice-1",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="invoices/invoice-1.pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )
    return ProcessingRecord(
        trace_id=trace_id,
        requestor_id="test-client",
        request=ProcessingRequest(
            trace_id=trace_id,
            requestor_id="test-client",
            documents=(document,),
            additional_info={"source": "test"},
        ),
        status=RequestStatus.QUEUED,
        documents=(
            DocumentProcessingRecord(
                document_id=document.document_id,
                declared_type=document.declared_type,
                status=DocumentStatus.PENDING,
            ),
        ),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def test_ledger_and_result_round_trip_and_reject_duplicate_trace(tmp_path) -> None:
    record = _record()
    repository = FilesystemJobRepository(tmp_path)
    repository.save(record)
    assert FilesystemJobRepository(tmp_path).get(record.trace_id) == record
    with pytest.raises(FileExistsError):
        repository.save(record)

    issue = ValidationIssue(
        code="missing_number",
        message="Invoice number is missing",
        severity=ValidationSeverity.ERROR,
    )
    result = ProcessingResult(
        trace_id=record.trace_id,
        requestor_id=record.requestor_id,
        documents=(
            DocumentProcessingRecord(
                document_id="invoice-1",
                declared_type=DocumentType.INVOICE,
                status=DocumentStatus.NEEDS_REVIEW,
                outcome_kind=ProcessingOutcomeKind.REVIEW_REQUIRED,
            ),
        ),
        additional_info=record.request.additional_info,
        outcome_kind=ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE,
        errors=(
            BusinessValidationFailure(
                code="missing_invoice_number",
                message=issue.message,
                issues=(issue,),
            ),
        ),
    )
    store = FilesystemResultStore(tmp_path)
    store.save(result)
    assert FilesystemResultStore(tmp_path).get(record.trace_id) == result


def test_directory_queue_claim_is_single_and_moves_to_completed(tmp_path) -> None:
    trace_id = uuid4()
    queue = FilesystemJobQueue(tmp_path, capacity=1)

    assert queue.try_enqueue(trace_id)
    assert not queue.try_enqueue(uuid4())
    assert FilesystemJobQueue(tmp_path, capacity=1).claim_next() == trace_id
    assert queue.claim_next() is None

    queue.complete(trace_id)
    assert not queue.try_enqueue(trace_id)
    assert (tmp_path / "queue" / "completed" / f"{trace_id}.json").exists()


def test_audit_events_append_with_model_and_token_information(tmp_path) -> None:
    trace_id = uuid4()
    writer = FilesystemAuditWriter(tmp_path)
    event = AuditEvent(
        trace_id=trace_id,
        event_type="classification",
        timestamp=datetime.now(UTC),
        outcome="success",
        document_id="invoice-1",
        stage="classification",
        llm_request={"prompt": "classify"},
        llm_response={"type": "invoice"},
        model_name="deterministic-classifier",
        model_parameters={"mode": "deterministic", "version": "1"},
        token_info={"input": 12, "output": 4, "total": 16, "estimated": True},
    )

    writer.write(event)
    writer.write(event)

    lines = (tmp_path / "audit" / f"{trace_id}.jsonl").read_text().splitlines()
    assert len(lines) == 2
    payload = json.loads(lines[0])
    assert payload["model_name"] == "deterministic-classifier"
    assert payload["model_parameters"]["version"] == "1"
    assert payload["llm_request"] == {"prompt": "classify"}
    assert payload["token_info"]["total"] == 16
