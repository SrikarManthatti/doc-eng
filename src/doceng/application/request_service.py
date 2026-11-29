from datetime import UTC, datetime
from threading import Lock
from typing import Any, Protocol
from uuid import UUID

from doceng.application.errors import (
    InvalidProcessingRequest,
    QueueCapacityExceeded,
    RequestNotFound,
    TraceIdAlreadyExists,
)
from doceng.domain.enums import (
    DocumentStatus,
    DocumentType,
    RequestStatus,
    StorageType,
)
from doceng.domain.errors import DomainValidationError
from doceng.domain.models import (
    DocumentProcessingRecord,
    DocumentReference,
    ProcessingRecord,
    ProcessingRequest,
    StorageReference,
)
from doceng.domain.state_machine import transition_request

RequestRecord = ProcessingRecord


class RequestRepository(Protocol):
    def get(self, trace_id: UUID) -> RequestRecord | None: ...

    def save(self, request: RequestRecord) -> None: ...


class RequestQueue(Protocol):
    def try_enqueue(self, trace_id: UUID) -> bool: ...


class DocumentRequestService:
    def __init__(
        self,
        repository: RequestRepository,
        queue: RequestQueue,
    ) -> None:
        self._repository = repository
        self._queue = queue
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
            if not self._queue.try_enqueue(trace_id):
                raise QueueCapacityExceeded()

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
            self._repository.save(record)
            return record

    def get_status(self, trace_id: UUID) -> RequestRecord:
        return self._get_request(trace_id)

    def get_result(self, trace_id: UUID) -> RequestRecord:
        return self._get_request(trace_id)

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
