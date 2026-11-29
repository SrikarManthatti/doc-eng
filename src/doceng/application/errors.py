from uuid import UUID


class ApplicationError(Exception):
    status_code: int
    code: str
    category: str
    message: str
    retryable: bool

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        category: str,
        message: str,
        retryable: bool,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.category = category
        self.message = message
        self.retryable = retryable


class TraceIdAlreadyExists(ApplicationError):
    def __init__(self, trace_id: UUID) -> None:
        super().__init__(
            status_code=409,
            code="trace_id_already_exists",
            category="conflict",
            message=f"A document request already exists for trace_id {trace_id}.",
            retryable=False,
        )


class QueueCapacityExceeded(ApplicationError):
    def __init__(self) -> None:
        super().__init__(
            status_code=503,
            code="queue_capacity_exceeded",
            category="capacity",
            message="The document request queue is at capacity.",
            retryable=True,
        )


class RequestNotFound(ApplicationError):
    def __init__(self, trace_id: UUID) -> None:
        super().__init__(
            status_code=404,
            code="request_not_found",
            category="not_found",
            message=f"No document request exists for trace_id {trace_id}.",
            retryable=False,
        )


class InvalidProcessingRequest(ApplicationError):
    def __init__(self, message: str) -> None:
        super().__init__(
            status_code=422,
            code="REQUEST_VALIDATION_ERROR",
            category="validation",
            message=message,
            retryable=False,
        )


class ServiceUnavailable(ApplicationError):
    def __init__(self) -> None:
        super().__init__(
            status_code=503,
            code="processing_service_unavailable",
            category="technical",
            message="The request could not be durably accepted.",
            retryable=True,
        )
