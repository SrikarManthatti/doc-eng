import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter

from doceng.application.extraction_registry import ExtractionSchemaRegistry
from doceng.application.extraction_validation import ExtractionValidator
from doceng.application.mock_classifier import DeterministicMockClassifier
from doceng.application.mock_extractor import DeterministicMockExtractor
from doceng.application.ports import DocumentClassifier
from doceng.application.processing_service import DocumentProcessingService
from doceng.bootstrap import create_app
from doceng.config import Settings
from doceng.domain.enums import (
    DocumentStatus,
    DocumentType,
    ProcessingOutcomeKind,
    RequestStatus,
)
from doceng.domain.errors import RecoverableProcessingError
from doceng.domain.models import (
    DocumentReference,
    ExtractionRequest,
    ExtractionResult,
    VerifiedDocument,
)
from doceng.infrastructure.document_verification import LocalPdfDocumentVerifier
from doceng.infrastructure.filesystem import (
    FilesystemAuditWriter,
    FilesystemJobQueue,
    FilesystemJobRepository,
    FilesystemResultStore,
)


def _settings(tmp_path: Path, *, capacity: int = 10) -> Settings:
    input_root = tmp_path / "input"
    document = input_root / "invoices" / "invoice-1.pdf"
    document.parent.mkdir(parents=True, exist_ok=True)
    _write_pdf(document, "invoice number 22")
    return Settings(
        data_root=tmp_path,
        input_root=input_root,
        max_queue_capacity=capacity,
        worker_poll_interval_seconds=0.01,
    )


def _write_pdf(path: Path, title: str) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({"/Title": title})
    with path.open("wb") as output:
        writer.write(output)


def _worker(
    settings: Settings,
    classifier: DocumentClassifier | None = None,
    extractor=None,
    document_type_registry=None,
) -> DocumentProcessingService:
    return DocumentProcessingService(
        repository=FilesystemJobRepository(settings.data_root),
        queue=FilesystemJobQueue(
            settings.data_root,
            settings.max_queue_capacity,
        ),
        result_store=FilesystemResultStore(settings.data_root),
        audit_writer=FilesystemAuditWriter(settings.data_root),
        verifier=LocalPdfDocumentVerifier(
            settings.input_root,
            settings.max_document_size_bytes,
        ),
        classifier=classifier or DeterministicMockClassifier(),
        max_attempts=settings.max_processing_attempts,
        extractor=extractor or DeterministicMockExtractor(),
        document_type_registry=document_type_registry or ExtractionSchemaRegistry(),
        extraction_validator=ExtractionValidator(),
        stale_processing_threshold_seconds=(
            settings.processing_stale_threshold_seconds
        ),
    )


async def _submit(
    settings: Settings,
    trace_id,
    document_type: str = "invoice",
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/document-requests",
            headers={
                "trace-id": str(trace_id),
                "requestor-id": "worker-test",
            },
            json={
                "documents": [
                    {
                        "document_id": "invoice-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "invoices/invoice-1.pdf",
                            "content_type": "application/pdf",
                        },
                        "document_type": document_type,
                    }
                ]
            },
        )
    assert response.status_code == 202


@pytest.mark.anyio
async def test_worker_completes_verified_classification_and_audit(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)
    worker = _worker(settings)

    assert worker.process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    result = FilesystemResultStore(tmp_path).get(trace_id)
    assert record is not None
    assert record.status is RequestStatus.COMPLETED
    assert record.documents[0].status is DocumentStatus.COMPLETED
    assert record.documents[0].classification is not None
    assert record.documents[0].classification.category.value == "invoice"
    assert result is not None
    assert result.documents[0].extracted_info["invoice_number"] == "22"
    assert result.documents[0].extracted_info["total_amount"] == "125.00"
    assert result.is_final
    audit = [
        json.loads(line)
        for line in (tmp_path / "audit" / f"{trace_id}.jsonl").read_text().splitlines()
    ]
    classification_event = next(
        event for event in audit if event["event_type"] == "document_classification"
    )
    assert classification_event["document_id"] == "invoice-1"
    assert classification_event["metadata"]["duration_seconds"] >= 0
    assert classification_event["token_info"]["estimated"] is True
    assert classification_event["llm_request"]["mock"] is True
    assert classification_event["llm_response"]["mock"] is True
    extraction_event = next(
        event for event in audit if event["event_type"] == "document_mock_extraction"
    )
    assert extraction_event["trace_id"] == str(trace_id)
    assert extraction_event["document_id"] == "invoice-1"
    assert extraction_event["llm_request"]["mock"] is True
    assert extraction_event["token_info"]["estimated"] is True
    assert any(
        event["event_type"] == "document_extraction_validation" for event in audit
    )


@pytest.mark.anyio
async def test_unclassified_document_completes_with_review_finding(tmp_path) -> None:
    settings = _settings(tmp_path)
    _write_pdf(
        settings.input_root / "invoices" / "invoice-1.pdf",
        "unrecognized document",
    )
    trace_id = uuid4()
    await _submit(settings, trace_id)

    _worker(settings).process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    result = FilesystemResultStore(tmp_path).get(trace_id)
    assert record is not None
    assert record.status is RequestStatus.COMPLETED
    assert record.documents[0].status is DocumentStatus.NEEDS_REVIEW
    assert result is not None
    assert result.errors[0].code == "document_unclassified"


@pytest.mark.anyio
async def test_declared_type_mismatch_is_a_review_finding(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id, document_type="payslips")

    _worker(settings).process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    assert record is not None
    assert record.status is RequestStatus.COMPLETED
    assert record.documents[0].status is DocumentStatus.NEEDS_REVIEW
    assert record.documents[0].errors[0].code == "declared_type_mismatch"
    assert record.documents[0].classification.category is DocumentType.INVOICE
    assert "invoice_number" in record.documents[0].extracted_info
    assert "employee_name" not in record.documents[0].extracted_info


@pytest.mark.anyio
async def test_multi_document_result_aggregates_review_and_success(tmp_path) -> None:
    settings = _settings(tmp_path)
    payslip_path = settings.input_root / "payslips" / "pay-1.pdf"
    payslip_path.parent.mkdir(parents=True)
    _write_pdf(payslip_path, "salary slip employee_name: Ada Lovelace")
    trace_id = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/document-requests",
            headers={
                "trace-id": str(trace_id),
                "requestor-id": "worker-test",
            },
            json={
                "documents": [
                    {
                        "document_id": "invoice-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "invoices/invoice-1.pdf",
                        },
                        "document_type": "invoice",
                    },
                    {
                        "document_id": "pay-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "payslips/pay-1.pdf",
                        },
                        "document_type": "invoice",
                    },
                ]
            },
        )
    assert response.status_code == 202

    assert _worker(settings).process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    result = FilesystemResultStore(tmp_path).get(trace_id)
    assert record is not None
    assert result is not None
    assert record.status is RequestStatus.COMPLETED
    assert result.is_final
    assert result.outcome_kind is ProcessingOutcomeKind.REVIEW_REQUIRED
    assert result.documents[0].status is DocumentStatus.COMPLETED
    assert result.documents[0].extracted_info["invoice_number"] == "22"
    assert result.documents[1].status is DocumentStatus.NEEDS_REVIEW
    assert result.documents[1].extracted_info["employee_name"] == "Ada Lovelace"
    assert result.documents[1].errors[0].code == "declared_type_mismatch"
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/v1/document-requests/{trace_id}/result")
    assert response.status_code == 200
    response_result = response.json()
    assert response_result["documents"][0]["extracted_info"]["invoice_number"] == "22"
    assert response_result["documents"][1]["errors"][0]["category"] == "review"
    assert response_result["errors"][0]["category"] == "review"


@pytest.mark.anyio
async def test_schema_validation_findings_are_not_technical_failures(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)

    class InvalidExtractor:
        def extract(self, request: ExtractionRequest):
            assert request.classification.category is DocumentType.INVOICE
            return ExtractionResult(extracted_info={"invoice_number": 12})

    assert _worker(settings, extractor=InvalidExtractor()).process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    result = FilesystemResultStore(tmp_path).get(trace_id)
    assert record is not None
    assert result is not None
    document = record.documents[0]
    assert record.status is RequestStatus.COMPLETED
    assert document.status is DocumentStatus.NEEDS_REVIEW
    assert document.outcome_kind is ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE
    assert {finding.code for finding in document.validation_findings} >= {
        "field_type_invalid",
        "required_field_missing",
    }
    assert document.errors[0].kind is ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE
    assert result.outcome_kind is ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE
    assert result.is_final


@pytest.mark.anyio
async def test_unsupported_extraction_schema_completes_with_review(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)

    class UnsupportedRegistry:
        def schema_for(self, document_type: object):
            assert document_type is DocumentType.INVOICE
            return None

        def selected_fields(self, document_type: object):
            assert document_type is DocumentType.INVOICE
            return ()

    assert _worker(
        settings, document_type_registry=UnsupportedRegistry()
    ).process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    assert record is not None
    assert record.status is RequestStatus.COMPLETED
    assert record.documents[0].status is DocumentStatus.NEEDS_REVIEW
    assert record.documents[0].errors[0].code == "unsupported_document_category"
    assert record.documents[0].extracted_info == {}


@pytest.mark.anyio
async def test_worker_recovers_a_claimed_request_after_crash(tmp_path) -> None:
    settings = _settings(tmp_path).model_copy(
        update={"processing_stale_threshold_seconds": 0.001}
    )
    trace_id = uuid4()
    await _submit(settings, trace_id)
    queue = FilesystemJobQueue(tmp_path, settings.max_queue_capacity)
    assert queue.claim_next() == trace_id
    repository = FilesystemJobRepository(tmp_path)
    record = repository.get(trace_id)
    assert record is not None
    repository.update(
        replace(
            record,
            status=RequestStatus.PROCESSING,
            documents=(replace(record.documents[0], status=DocumentStatus.VERIFYING),),
            attempt_count=1,
        )
    )

    threading.Event().wait(0.01)
    worker = _worker(settings)
    worker.recover()

    recovered = repository.get(trace_id)
    assert recovered is not None
    assert recovered.status is RequestStatus.QUEUED
    assert recovered.documents[0].status is DocumentStatus.PENDING
    assert (tmp_path / "queue" / "pending" / f"{trace_id}.json").exists()
    assert worker.process_next()
    assert repository.get(trace_id).status is RequestStatus.COMPLETED


@pytest.mark.anyio
async def test_worker_recovery_settles_terminal_claims(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)
    queue = FilesystemJobQueue(tmp_path, settings.max_queue_capacity)
    assert queue.claim_next() == trace_id
    repository = FilesystemJobRepository(tmp_path)
    record = repository.get(trace_id)
    assert record is not None
    repository.update(replace(record, status=RequestStatus.COMPLETED))

    _worker(settings).recover()

    assert (tmp_path / "queue" / "completed" / f"{trace_id}.json").exists()
    assert not (tmp_path / "queue" / "processing" / f"{trace_id}.json").exists()


@pytest.mark.anyio
async def test_worker_does_not_reclaim_a_fresh_processing_manifest(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)
    queue = FilesystemJobQueue(tmp_path, settings.max_queue_capacity)
    assert queue.claim_next() == trace_id
    repository = FilesystemJobRepository(tmp_path)
    record = repository.get(trace_id)
    assert record is not None
    repository.update(
        replace(
            record,
            status=RequestStatus.PROCESSING,
            attempt_count=1,
            updated_at=datetime.now(UTC),
        )
    )

    _worker(settings).recover()

    assert repository.get(trace_id).status is RequestStatus.PROCESSING
    assert (tmp_path / "queue" / "processing" / f"{trace_id}.json").exists()
    assert not (tmp_path / "queue" / "pending" / f"{trace_id}.json").exists()


@pytest.mark.anyio
async def test_recovery_requeues_orphan_ledger_after_stale_threshold(tmp_path) -> None:
    settings = _settings(tmp_path).model_copy(
        update={"processing_stale_threshold_seconds": 0.001}
    )
    trace_id = uuid4()
    await _submit(settings, trace_id)
    queue = FilesystemJobQueue(tmp_path, settings.max_queue_capacity)
    queue.cancel(trace_id)
    repository = FilesystemJobRepository(tmp_path)
    record = repository.get(trace_id)
    assert record is not None
    repository.update(
        replace(
            record,
            updated_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )

    _worker(settings).recover()

    assert (tmp_path / "queue" / "pending" / f"{trace_id}.json").exists()
    recovered = repository.get(trace_id)
    assert recovered is not None
    assert recovered.status is RequestStatus.QUEUED
    audit = [
        json.loads(line)
        for line in (tmp_path / "audit" / f"{trace_id}.jsonl").read_text().splitlines()
    ]
    assert any(event["event_type"] == "request_recovered" for event in audit)


@pytest.mark.anyio
async def test_recovery_dead_letters_queue_entry_without_ledger(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    queue = FilesystemJobQueue(tmp_path, settings.max_queue_capacity)
    assert queue.try_enqueue(trace_id)

    _worker(settings).recover()

    assert (tmp_path / "queue" / "dead-letter" / f"{trace_id}.json").exists()
    audit = json.loads(
        (tmp_path / "audit" / f"{trace_id}.jsonl").read_text().splitlines()[0]
    )
    assert audit["event_type"] == "recovery_missing_ledger"
    assert audit["trace_id"] == str(trace_id)


@pytest.mark.anyio
async def test_recovery_completes_ledger_from_final_result(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)
    queue = FilesystemJobQueue(tmp_path, settings.max_queue_capacity)
    assert queue.claim_next() == trace_id
    repository = FilesystemJobRepository(tmp_path)
    record = repository.get(trace_id)
    staged_result = FilesystemResultStore(tmp_path).get(trace_id)
    assert record is not None
    assert staged_result is not None
    finalized_document = replace(
        record.documents[0],
        status=DocumentStatus.COMPLETED,
        extracted_info={"invoice_number": "INV-RECOVERED"},
    )
    FilesystemResultStore(tmp_path).save(
        replace(
            staged_result,
            documents=(finalized_document,),
            is_final=True,
        )
    )
    repository.update(replace(record, status=RequestStatus.PROCESSING, attempt_count=1))

    _worker(settings).recover()

    recovered = repository.get(trace_id)
    assert recovered is not None
    assert recovered.status is RequestStatus.COMPLETED
    assert recovered.documents[0].extracted_info["invoice_number"] == "INV-RECOVERED"
    assert (tmp_path / "queue" / "completed" / f"{trace_id}.json").exists()


@pytest.mark.anyio
async def test_technical_classifier_failure_is_retried_without_review_status(
    tmp_path,
) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)

    class FailOnceClassifier:
        failures_remaining = 1

        def classify(
            self,
            reference: DocumentReference,
            verified_document: VerifiedDocument,
        ):
            if self.failures_remaining:
                self.failures_remaining -= 1
                raise RecoverableProcessingError("temporary classifier failure")
            return DeterministicMockClassifier().classify(
                reference,
                verified_document,
            )

    worker = _worker(settings, FailOnceClassifier())
    assert worker.process_next()
    repository = FilesystemJobRepository(tmp_path)
    after_failure = repository.get(trace_id)
    assert after_failure is not None
    assert after_failure.status is RequestStatus.QUEUED
    assert after_failure.documents[0].status is DocumentStatus.PENDING

    assert worker.process_next()
    completed = repository.get(trace_id)
    assert completed is not None
    assert completed.status is RequestStatus.COMPLETED
    assert completed.attempt_count == 2
    audit = [
        json.loads(line)
        for line in (tmp_path / "audit" / f"{trace_id}.jsonl").read_text().splitlines()
    ]
    assert sum(event["event_type"] == "request_retry_scheduled" for event in audit) == 1


@pytest.mark.anyio
async def test_retries_are_bounded_and_exhaustion_is_terminal(tmp_path) -> None:
    settings = _settings(tmp_path).model_copy(update={"max_processing_attempts": 2})
    trace_id = uuid4()
    await _submit(settings, trace_id)

    class AlwaysFailClassifier:
        def classify(self, reference, verified_document):
            assert verified_document.reference == reference
            raise RecoverableProcessingError("temporary classifier failure")

    worker = _worker(settings, AlwaysFailClassifier())
    assert worker.process_next()
    assert FilesystemJobRepository(tmp_path).get(trace_id).status is (
        RequestStatus.QUEUED
    )
    assert worker.process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    result = FilesystemResultStore(tmp_path).get(trace_id)
    assert record is not None
    assert result is not None
    assert record.status is RequestStatus.FAILED
    assert record.attempt_count == 2
    assert record.errors[0].code == "retry_exhausted"
    assert record.errors[0].retryable is False
    assert result.is_final
    assert (tmp_path / "queue" / "dead-letter" / f"{trace_id}.json").exists()


@pytest.mark.anyio
async def test_nontransient_os_failure_is_not_retried(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)

    class BrokenClassifier:
        def classify(self, reference, verified_document):
            assert verified_document.reference == reference
            raise PermissionError("configuration defect")

    assert _worker(settings, BrokenClassifier()).process_next()

    record = FilesystemJobRepository(tmp_path).get(trace_id)
    assert record is not None
    assert record.status is RequestStatus.FAILED
    assert record.attempt_count == 1
    assert record.errors[0].code == "non_recoverable_processing_failure"
    assert record.errors[0].retryable is False
    assert (tmp_path / "queue" / "dead-letter" / f"{trace_id}.json").exists()


@pytest.mark.anyio
async def test_graceful_shutdown_finishes_current_request(tmp_path) -> None:
    settings = _settings(tmp_path)
    trace_id = uuid4()
    await _submit(settings, trace_id)
    classification_started = threading.Event()
    release_classifier = threading.Event()

    class BlockingClassifier:
        def classify(
            self,
            reference: DocumentReference,
            verified_document: VerifiedDocument,
        ):
            classification_started.set()
            assert release_classifier.wait(timeout=2)
            return DeterministicMockClassifier().classify(
                reference,
                verified_document,
            )

    worker = _worker(settings, BlockingClassifier())
    stop_event = threading.Event()
    thread = threading.Thread(
        target=worker.run,
        args=(stop_event, 0.01),
        daemon=True,
    )
    thread.start()
    assert classification_started.wait(timeout=2)
    stop_event.set()
    release_classifier.set()
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert FilesystemJobRepository(tmp_path).get(trace_id).status is (
        RequestStatus.COMPLETED
    )


@pytest.mark.anyio
async def test_intake_rejects_missing_and_aggregate_oversize_documents(
    tmp_path,
) -> None:
    settings = _settings(tmp_path)
    document = settings.input_root / "invoices" / "invoice-1.pdf"
    document.unlink()
    trace_id = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)),
        base_url="http://test",
    ) as client:
        missing = await client.post(
            "/v1/document-requests",
            headers={"trace-id": str(trace_id), "requestor-id": "test"},
            json={
                "documents": [
                    {
                        "document_id": "invoice-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "invoices/invoice-1.pdf",
                        },
                        "document_type": "invoice",
                    }
                ]
            },
        )
    assert missing.status_code == 422
    assert not (tmp_path / "ledger" / f"{trace_id}.json").exists()

    settings = _settings(tmp_path / "second")
    first_pdf = settings.input_root / "invoices" / "invoice-1.pdf"
    second_pdf = settings.input_root / "invoices" / "invoice-2.pdf"
    second_pdf.write_bytes(first_pdf.read_bytes())
    settings = settings.model_copy(
        update={"max_request_size_bytes": first_pdf.stat().st_size + 1}
    )
    trace_id = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)),
        base_url="http://test",
    ) as client:
        oversized = await client.post(
            "/v1/document-requests",
            headers={"trace-id": str(trace_id), "requestor-id": "test"},
            json={
                "documents": [
                    {
                        "document_id": "invoice-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "invoices/invoice-1.pdf",
                        },
                        "document_type": "invoice",
                    },
                    {
                        "document_id": "invoice-2",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "invoices/invoice-2.pdf",
                        },
                        "document_type": "invoice",
                    },
                ]
            },
        )
    assert oversized.status_code == 422
    assert not (settings.data_root / "ledger" / f"{trace_id}.json").exists()
