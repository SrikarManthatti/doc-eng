from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol
from uuid import UUID

from doceng.application.errors import (
    QueueCapacityExceeded,
    RequestNotFound,
    TraceIdAlreadyExists,
)
from doceng.domain.enums import DocumentStatus, RequestStatus


@dataclass(frozen=True)
class RequestRecord:
    trace_id: UUID
    requestor_id: str
    submission: dict[str, Any]
    status: RequestStatus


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
        with self._submission_lock:
            if self._repository.get(trace_id) is not None:
                raise TraceIdAlreadyExists(trace_id)
            if not self._queue.try_enqueue(trace_id):
                raise QueueCapacityExceeded()

            request = RequestRecord(
                trace_id=trace_id,
                requestor_id=requestor_id,
                submission=submission,
                status=RequestStatus.QUEUED,
            )
            self._repository.save(request)
            return request

    def get_status(self, trace_id: UUID) -> RequestRecord:
        return self._get_request(trace_id)

    def get_result(self, trace_id: UUID) -> RequestRecord:
        return self._get_request(trace_id)

    def _get_request(self, trace_id: UUID) -> RequestRecord:
        request = self._repository.get(trace_id)
        if request is None:
            raise RequestNotFound(trace_id)
        return request


def pending_document_statuses(
    request: RequestRecord,
) -> list[tuple[str, DocumentStatus]]:
    documents = request.submission["documents"]
    return [(document["document_id"], DocumentStatus.PENDING) for document in documents]
