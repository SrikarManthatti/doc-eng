from collections import deque
from threading import Lock
from uuid import UUID

from doceng.application.request_service import RequestRecord


class InMemoryRequestRepository:
    def __init__(self) -> None:
        self._requests: dict[UUID, RequestRecord] = {}
        self._lock = Lock()

    def get(self, trace_id: UUID) -> RequestRecord | None:
        with self._lock:
            return self._requests.get(trace_id)

    def save(self, request: RequestRecord) -> None:
        with self._lock:
            self._requests[request.trace_id] = request


class InMemoryRequestQueue:
    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._pending: deque[UUID] = deque()
        self._lock = Lock()

    def try_enqueue(self, trace_id: UUID) -> bool:
        with self._lock:
            if len(self._pending) >= self._capacity:
                return False
            self._pending.append(trace_id)
            return True

    def contains(self, trace_id: UUID) -> bool:
        with self._lock:
            return trace_id in self._pending
