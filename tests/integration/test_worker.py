import json
import threading
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter

from doceng.application.mock_classifier import DeterministicMockClassifier
from doceng.application.ports import DocumentClassifier
from doceng.application.processing_service import DocumentProcessingService
from doceng.bootstrap import create_app
from doceng.config import Settings
from doceng.domain.enums import DocumentStatus, RequestStatus
from doceng.domain.models import DocumentReference, VerifiedDocument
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
    assert result.documents[0].extracted_info == {}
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


@pytest.mark.anyio
async def test_worker_recovers_a_claimed_request_after_crash(tmp_path) -> None:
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
            documents=(replace(record.documents[0], status=DocumentStatus.VERIFYING),),
            attempt_count=1,
        )
    )

    worker = _worker(settings)
    worker.recover()

    recovered = repository.get(trace_id)
    assert recovered is not None
    assert recovered.status is RequestStatus.QUEUED
    assert recovered.documents[0].status is DocumentStatus.PENDING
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
                raise OSError("temporary classifier failure")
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
