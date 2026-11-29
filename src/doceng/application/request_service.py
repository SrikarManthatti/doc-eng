from datetime import UTC, datetime
from threading import Lock
from typing import Any
from uuid import UUID

from doceng.application.errors import (
    InvalidProcessingRequest,
    QueueCapacityExceeded,
    RequestNotFound,
    TraceIdAlreadyExists,
)
from doceng.application.ports import (
    AuditWriter,
    DocumentSource,
    DocumentVerifier,
    JobQueue,
    JobRepository,
    ResultStore,
)
from doceng.domain.enums import (
    DocumentStatus,
    DocumentType,
    RequestStatus,
    StorageType,
)
from doceng.domain.errors import DomainValidationError
from doceng.domain.models import (
    AuditEvent,
    DocumentProcessingRecord,
    DocumentReference,
    ProcessingRecord,
    ProcessingRequest,
    ProcessingResult,
    StorageReference,
)
from doceng.domain.state_machine import transition_request

RequestRecord = ProcessingRecord


class DocumentRequestService:
    def __init__(
        self,
        repository: JobRepository,
        queue: JobQueue,
        result_store: ResultStore,
        audit_writer: AuditWriter,
        document_source: DocumentSource | None = None,
        document_verifier: DocumentVerifier | None = None,
    ) -> None:
        self._repository = repository
        self._queue = queue
        self._result_store = result_store
        self._audit_writer = audit_writer
        self._document_source = document_source
        self._document_verifier = document_verifier
        self._submission_lock = Lock()

    def submit(
        self,
        trace_id: UUID,
        requestor_id: str,
        submission: dict[str, Any],
    ) -> RequestRecord:
        try:
            processing_request = self._to_processing_request(
                trace_id,
                requestor_id,
                submission,
            )
        except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
            raise InvalidProcessingRequest(str(exc)) from exc

        if self._document_verifier is not None:
            if hasattr(self._document_verifier, "verify_many"):
                verified_request = self._document_verifier.verify_many(
                    processing_request.documents,
                    trace_id,
                )
                aggregate_rejections = tuple(
                    outcome for outcome in verified_request if not outcome.valid
                )
                if aggregate_rejections:
                    first = aggregate_rejections[0]
                    raise InvalidProcessingRequest(
                        first.message or "Document verification failed.",
                    )
            else:
                verification_outcomes = tuple(
                    self._document_verifier.verify(document, trace_id)
                    for document in processing_request.documents
                )
                rejected = tuple(
                    outcome for outcome in verification_outcomes if not outcome.valid
                )
                if rejected:
                    first = rejected[0]
                    raise InvalidProcessingRequest(
                        first.message or "Document verification failed.",
                    )

        now = datetime.now(UTC)
        status = transition_request(RequestStatus.RECEIVED, RequestStatus.QUEUED)
        document_records = tuple(
            DocumentProcessingRecord(
                document_id=document.document_id,
                declared_type=document.declared_type,
                status=DocumentStatus.PENDING,
            )
            for document in processing_request.documents
        )

        with self._submission_lock:
            if self._repository.get(trace_id) is not None:
                raise TraceIdAlreadyExists(trace_id)

            record = ProcessingRecord(
                trace_id=trace_id,
                requestor_id=requestor_id,
                request=processing_request,
                status=status,
                documents=document_records,
                attempt_count=0,
                created_at=now,
                updated_at=now,
            )
            try:
                self._repository.save(record)
            except FileExistsError as exc:
                raise TraceIdAlreadyExists(trace_id) from exc

            try:
                self._result_store.save(
                    ProcessingResult(
                        trace_id=trace_id,
                        requestor_id=requestor_id,
                        documents=document_records,
                        additional_info=processing_request.additional_info,
                        outcome_kind=record.outcome_kind,
                        errors=record.errors,
                    )
                )
                if not self._queue.try_enqueue(trace_id):
                    raise QueueCapacityExceeded()
            except QueueCapacityExceeded:
                self._result_store.delete(trace_id)
                self._repository.delete(trace_id)
                raise
            except OSError:
                self._queue.cancel(trace_id)
                self._result_store.delete(trace_id)
                self._repository.delete(trace_id)
                raise

            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="request_enqueued",
                    timestamp=now,
                    outcome="success",
                    stage="intake",
                    metadata={"document_count": len(document_records)},
                )
            )
            return record

    def get_status(self, trace_id: UUID) -> RequestRecord:
        return self._get_request(trace_id)

    def get_result(self, trace_id: UUID) -> ProcessingResult:
        self._get_request(trace_id)
        result = self._result_store.get(trace_id)
        if result is None:
            raise RequestNotFound(trace_id)
        return result

    def _get_request(self, trace_id: UUID) -> RequestRecord:
        request = self._repository.get(trace_id)
        if request is None:
            raise RequestNotFound(trace_id)
        return request

    @staticmethod
    def _to_processing_request(
        trace_id: UUID,
        requestor_id: str,
        submission: dict[str, Any],
    ) -> ProcessingRequest:
        document_references: list[DocumentReference] = []
        for document in submission["documents"]:
            storage = document["storage_info"]
            document_references.append(
                DocumentReference(
                    document_id=document["document_id"],
                    storage=StorageReference(
                        storage_type=StorageType(storage["storage_type"]),
                        path=storage["path"],
                        file_name=storage.get("file_name"),
                        content_type=storage.get("content_type"),
                    ),
                    declared_type=DocumentType(document["document_type"]),
                )
            )
        return ProcessingRequest(
            trace_id=trace_id,
            requestor_id=requestor_id,
            documents=tuple(document_references),
            additional_info=submission.get("additional_info", {}),
        )


def pending_document_statuses(
    request: RequestRecord,
) -> list[tuple[str, DocumentStatus]]:
    return [(document.document_id, document.status) for document in request.documents]
