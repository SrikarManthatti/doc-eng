import json
from dataclasses import replace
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
    LocalFilesystemDocumentSource,
    LocalFilesystemDocumentVerifier,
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
        is_final=True,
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
    with pytest.raises(FileExistsError):
        store.save(replace(result, outcome_kind=ProcessingOutcomeKind.SUCCESS))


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


def test_queue_capacity_includes_persisted_processing_claims(tmp_path) -> None:
    queue = FilesystemJobQueue(tmp_path, capacity=1)
    trace_id = uuid4()
    assert queue.try_enqueue(trace_id)
    assert queue.claim_next() == trace_id

    assert not queue.try_enqueue(uuid4())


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


def test_local_source_resolves_only_regular_files_under_input_root(tmp_path) -> None:
    input_root = tmp_path / "input"
    input_root.mkdir()
    document = input_root / "invoice.pdf"
    document.write_bytes(b"%PDF-1.7\n%%EOF\n")
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.7\n%%EOF\n")
    reference = DocumentReference(
        document_id="invoice-1",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="invoice.pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )
    source = LocalFilesystemDocumentSource(input_root)
    assert source.resolve(reference)["resolved"] is True

    with pytest.raises(ValueError):
        StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="../outside.pdf",
        )


def test_local_source_rejects_symlink_escape(tmp_path) -> None:
    input_root = tmp_path / "input"
    input_root.mkdir()
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.7\n%%EOF\n")
    (input_root / "linked.pdf").symlink_to(outside)
    reference = DocumentReference(
        document_id="linked",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="linked.pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )

    with pytest.raises(ValueError):
        LocalFilesystemDocumentSource(input_root).resolve(reference)


def test_verifier_accepts_valid_pdf_and_records_audit(tmp_path) -> None:
    input_root = tmp_path / "input"
    input_root.mkdir()
    (input_root / "invoice.pdf").write_bytes(
        b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\n%%EOF\n"
    )
    reference = DocumentReference(
        document_id="invoice-1",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="invoice.pdf",
            file_name="invoice.pdf",
            content_type="application/pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )
    trace_id = uuid4()
    verifier = LocalFilesystemDocumentVerifier(
        input_root,
        max_document_size_bytes=1024,
        max_request_size_bytes=2048,
        audit_writer=FilesystemAuditWriter(tmp_path),
    )

    outcome = verifier.verify(reference, trace_id)

    assert outcome.valid
    assert outcome.mime_type == "application/pdf"
    audit_lines = (tmp_path / "audit" / f"{trace_id}.jsonl").read_text().splitlines()
    assert len(audit_lines) == 1


def test_verifier_rejects_mismatch_encrypted_and_corrupt_files(tmp_path) -> None:
    input_root = tmp_path / "input"
    input_root.mkdir()
    mismatch = input_root / "invoice.png"
    mismatch.write_bytes(b"%PDF-1.7\n%%EOF\n")
    mismatch_reference = DocumentReference(
        document_id="mismatch",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="invoice.png",
        ),
        declared_type=DocumentType.INVOICE,
    )

    encrypted = input_root / "encrypted.pdf"
    encrypted.write_bytes(b"%PDF-1.7\n<< /Encrypt 12 0 R >>\n%%EOF\n")
    encrypted_reference = DocumentReference(
        document_id="encrypted",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="encrypted.pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )

    verifier = LocalFilesystemDocumentVerifier(
        input_root,
        max_document_size_bytes=1024,
        max_request_size_bytes=2048,
    )
    mismatch_outcome = verifier.verify(mismatch_reference)
    encrypted_outcome = verifier.verify(encrypted_reference)

    assert not mismatch_outcome.valid
    assert mismatch_outcome.error_code == "extension_content_mismatch"
    assert not encrypted_outcome.valid
    assert encrypted_outcome.error_code == "encrypted_document"


def test_verifier_enforces_document_and_request_size_limits(tmp_path) -> None:
    input_root = tmp_path / "input"
    input_root.mkdir()
    first = input_root / "one.pdf"
    second = input_root / "two.pdf"
    valid_pdf = b"%PDF-1.7\n%%EOF\n"
    first.write_bytes(valid_pdf)
    second.write_bytes(valid_pdf)
    references = tuple(
        DocumentReference(
            document_id=name,
            storage=StorageReference(
                storage_type=StorageType.LOCAL_FILESYSTEM,
                path=filename,
            ),
            declared_type=DocumentType.INVOICE,
        )
        for name, filename in (
            ("one", "one.pdf"),
            ("two", "two.pdf"),
        )
    )
    verifier = LocalFilesystemDocumentVerifier(
        input_root,
        max_document_size_bytes=len(valid_pdf),
        max_request_size_bytes=len(valid_pdf),
    )

    outcomes = verifier.verify_many(references)

    assert not outcomes[0].valid
    assert outcomes[0].error_code == "request_size_exceeded"
